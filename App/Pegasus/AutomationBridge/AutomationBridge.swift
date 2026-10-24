import Foundation
import Darwin

private enum PersistentWorkerError: LocalizedError {
    case launchFailed(String)
    case workerExited
    case workerTimedOut
    case emptyResponse

    var errorDescription: String? {
        switch self {
        case .launchFailed(let detail): return detail
        case .workerExited: return "Automation worker exited before returning a response."
        case .workerTimedOut: return "Automation worker exceeded its watchdog deadline and was restarted."
        case .emptyResponse: return "Automation worker returned an empty response."
        }
    }
}

private actor PersistentAutomationWorker {
    static let shared = PersistentAutomationWorker()

    private var process: Process?
    private var inputHandle: FileHandle?
    private var outputHandle: FileHandle?
    private var outputBuffer = Data()

    func request(
        _ commandData: Data,
        workerURL: URL,
        timeout: TimeInterval?
    ) throws -> Data {
        try ensureRunning(workerURL: workerURL)
        let startedAt = Date()
        let watchedProcess = process
        let watchdog: DispatchSourceTimer? = timeout.map { deadline in
            let timer = DispatchSource.makeTimerSource(queue: .global(qos: .utility))
            timer.schedule(deadline: .now() + deadline)
            timer.setEventHandler {
                if watchedProcess?.isRunning == true {
                    watchedProcess?.terminate()
                }
            }
            timer.resume()
            return timer
        }

        do {
            let response = try writeAndRead(commandData)
            watchdog?.cancel()
            return response
        } catch {
            watchdog?.cancel()
            stop()
            try? ensureRunning(workerURL: workerURL)
            if let timeout,
               Date().timeIntervalSince(startedAt) >= timeout - 0.25 {
                throw PersistentWorkerError.workerTimedOut
            }
            throw error
        }
    }

    private func ensureRunning(workerURL: URL) throws {
        if let process, process.isRunning, inputHandle != nil, outputHandle != nil {
            return
        }

        let process = Process()
        let input = Pipe()
        let output = Pipe()
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice

        let bundledBinaryCandidates = [
            Bundle.main.resourceURL?
                .appendingPathComponent("automation-worker")
                .appendingPathComponent("council-automation-worker"),
            Bundle.main.resourceURL?
                .appendingPathComponent("Automation")
                .appendingPathComponent("council-automation-worker")
                .appendingPathComponent("council-automation-worker")
        ].compactMap { $0 }

        let projectRoot = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
        let localVenvPython = projectRoot.appendingPathComponent(".venv/bin/python")

        if let bundledBinaryURL = bundledBinaryCandidates.first(where: {
            FileManager.default.isExecutableFile(atPath: $0.path)
        }) {
            process.executableURL = bundledBinaryURL
            process.arguments = []
        } else if FileManager.default.fileExists(atPath: localVenvPython.path) {
            process.executableURL = localVenvPython
            process.arguments = [workerURL.path]
        } else {
            process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
            process.arguments = ["python3", workerURL.path]
        }

        do {
            try process.run()
        } catch {
            throw PersistentWorkerError.launchFailed(error.localizedDescription)
        }

        self.process = process
        inputHandle = input.fileHandleForWriting
        outputHandle = output.fileHandleForReading
        outputBuffer.removeAll(keepingCapacity: true)
    }

    private func writeAndRead(_ commandData: Data) throws -> Data {
        guard let inputHandle, let outputHandle, process?.isRunning == true else {
            throw PersistentWorkerError.workerExited
        }

        var framedCommand = commandData
        framedCommand.append(0x0A)
        try inputHandle.write(contentsOf: framedCommand)

        while true {
            if let newlineIndex = outputBuffer.firstIndex(of: 0x0A) {
                let line = outputBuffer[..<newlineIndex]
                outputBuffer.removeSubrange(...newlineIndex)
                guard !line.isEmpty else { continue }
                return Data(line)
            }

            let chunk = outputHandle.availableData
            guard !chunk.isEmpty else {
                throw PersistentWorkerError.workerExited
            }
            outputBuffer.append(chunk)
        }
    }

    private func stop() {
        try? inputHandle?.close()
        try? outputHandle?.close()
        if let process, process.isRunning {
            process.terminate()

            let gracefulDeadline = Date().addingTimeInterval(2.0)
            while process.isRunning && Date() < gracefulDeadline {
                Thread.sleep(forTimeInterval: 0.05)
            }

            if process.isRunning {
                kill(process.processIdentifier, SIGKILL)
                let forcedDeadline = Date().addingTimeInterval(1.0)
                while process.isRunning && Date() < forcedDeadline {
                    Thread.sleep(forTimeInterval: 0.05)
                }
            }
        }
        process = nil
        inputHandle = nil
        outputHandle = nil
        outputBuffer.removeAll(keepingCapacity: false)
    }
}

struct AutomationBridge {
    var workerURL: URL

    private func makeSyntheticSessionError(
        for command: AutomationCommand,
        detail: String,
        status: String = "failed"
    ) -> AutomationSessionResult {
        let sessionID = command.sessionId ?? ""
        let selectedProviders = command.providers ?? (command.provider.isEmpty ? [] : [command.provider])
        let message = detail.isEmpty ? "automation_worker_invalid_json" : String(detail.prefix(2000))
        var providerMap: [String: AutomationResult] = [:]
        for provider in selectedProviders {
            providerMap[provider] = AutomationResult(
                ok: false,
                provider: provider,
                status: "error",
                text: nil,
                reason: message,
                captureMethod: nil,
                promptEchoVerified: nil,
                newTurnVerified: nil,
                error: message
            )
        }
        return AutomationSessionResult(
            ok: false,
            status: status,
            sessionId: sessionID,
            providers: providerMap
        )
    }

    func sessionEventsURL(sessionId: String) -> URL {
        FileManager.default.temporaryDirectory
            .appendingPathComponent("Pegasus", isDirectory: true)
            .appendingPathComponent("Runs", isDirectory: true)
            .appendingPathComponent("\(sessionId).events.jsonl")
    }

    private func sessionCancellationURL(sessionId: String) -> URL {
        FileManager.default.temporaryDirectory
            .appendingPathComponent("Pegasus", isDirectory: true)
            .appendingPathComponent("Runs", isDirectory: true)
            .appendingPathComponent("\(sessionId).cancel")
    }

    func resetSessionCancellation(sessionId: String) {
        try? FileManager.default.removeItem(
            at: sessionCancellationURL(sessionId: sessionId)
        )
    }

    func cancelSession(sessionId: String) {
        let url = sessionCancellationURL(sessionId: sessionId)
        try? FileManager.default.createDirectory(
            at: url.deletingLastPathComponent(),
            withIntermediateDirectories: true
        )
        _ = FileManager.default.createFile(atPath: url.path, contents: Data())
    }

    init(workerURL: URL? = nil) {
        if let workerURL {
            self.workerURL = workerURL
        } else if let bundleURL = Bundle.main.url(
            forResource: "nodriver_worker",
            withExtension: "py",
            subdirectory: "automation"
        ) {
            self.workerURL = bundleURL
        } else if let bundleURL = Bundle.main.url(
            forResource: "nodriver_worker",
            withExtension: "py"
        ) {
            self.workerURL = bundleURL
        } else {
            self.workerURL = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
                .appendingPathComponent("automation/nodriver_worker.py")
        }
    }

    func send(_ command: AutomationCommand) async -> AutomationResult {
        do {
            let commandData = try JSONEncoder().encode(command)
            let resultData = try await PersistentAutomationWorker.shared.request(
                commandData,
                workerURL: workerURL,
                timeout: 150
            )
            return try JSONDecoder().decode(AutomationResult.self, from: resultData)
        } catch {
            return AutomationResult(
                ok: false,
                provider: command.provider,
                status: "manual_fallback_required",
                text: nil,
                reason: error.localizedDescription,
                captureMethod: nil,
                error: error.localizedDescription
            )
        }
    }

    func sendSession(_ command: AutomationCommand) async -> AutomationSessionResult {
        do {
            let commandData = try JSONEncoder().encode(command)
            let resultData = try await PersistentAutomationWorker.shared.request(
                commandData,
                workerURL: workerURL,
                timeout: nil
            )
            return try JSONDecoder().decode(AutomationSessionResult.self, from: resultData)
        } catch {
            return makeSyntheticSessionError(for: command, detail: error.localizedDescription)
        }
    }
}
