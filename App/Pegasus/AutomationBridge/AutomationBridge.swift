import Foundation

struct AutomationBridge {
    var workerURL: URL

    private let sessionTimeout: TimeInterval = 900

    private func makeSyntheticSessionError(for command: AutomationCommand, detail: String, status: String = "failed") -> AutomationSessionResult {
        let sessionID = command.sessionId ?? ""
        let providers = (command.providers ?? (command.provider.isEmpty ? [] : [command.provider]))
        let message = detail.isEmpty ? "automation_worker_invalid_json" : String(detail.prefix(2000))
        var providerMap: [String: AutomationResult] = [:]
        for provider in providers {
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
        let baseDirectory = FileManager.default.temporaryDirectory
            .appendingPathComponent("Pegasus", isDirectory: true)
            .appendingPathComponent("Runs", isDirectory: true)
        return baseDirectory.appendingPathComponent("\(sessionId).events.jsonl")
    }

    private func sessionStateURL(sessionId: String) -> URL {
        let baseDirectory = FileManager.default.temporaryDirectory
            .appendingPathComponent("Pegasus", isDirectory: true)
            .appendingPathComponent("Runs", isDirectory: true)
        return baseDirectory.appendingPathComponent("\(sessionId).json")
    }

    private func loadPartialSessionResult(for command: AutomationCommand, fallbackStatus: String) -> AutomationSessionResult? {
        guard let sessionId = command.sessionId, !sessionId.isEmpty else { return nil }
        let url = sessionStateURL(sessionId: sessionId)
        guard
            let data = try? Data(contentsOf: url),
            let payload = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
            let providerStates = payload["provider_states"] as? [String: [String: Any]]
        else {
            return nil
        }

        var providers: [String: AutomationResult] = [:]
        for (provider, state) in providerStates {
            providers[provider] = AutomationResult(
                ok: state["ok"] as? Bool ?? false,
                provider: provider,
                status: state["status"] as? String ?? "error",
                text: state["text"] as? String,
                reason: state["reason"] as? String,
                captureMethod: state["captureMethod"] as? String,
                promptEchoVerified: state["promptEchoVerified"] as? Bool,
                newTurnVerified: state["newTurnVerified"] as? Bool,
                error: state["error"] as? String
            )
        }

        return AutomationSessionResult(
            ok: payload["ok"] as? Bool ?? false,
            status: payload["phase"] as? String ?? fallbackStatus,
            sessionId: sessionId,
            providers: providers
        )
    }

    init(workerURL: URL? = nil) {
        if let workerURL {
            self.workerURL = workerURL
        } else if let bundleURL = Bundle.main.url(forResource: "nodriver_worker", withExtension: "py", subdirectory: "automation") {
            self.workerURL = bundleURL
        } else if let bundleURL = Bundle.main.url(forResource: "nodriver_worker", withExtension: "py") {
            self.workerURL = bundleURL
        } else {
            self.workerURL = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
                .appendingPathComponent("automation/nodriver_worker.py")
        }
    }

    func send(_ command: AutomationCommand) async -> AutomationResult {
        do {
            let process = Process()
            
            // Check for bundled frozen binary first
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
            
            if let bundledBinaryURL = bundledBinaryCandidates.first(where: { FileManager.default.fileExists(atPath: $0.path) }) {
                process.executableURL = bundledBinaryURL
                process.arguments = []
            } else if FileManager.default.fileExists(atPath: localVenvPython.path) {
                process.executableURL = localVenvPython
                process.arguments = [workerURL.path]
            } else {
                process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
                process.arguments = ["python3", workerURL.path]
            }

            let input = Pipe()
            let output = Pipe()
            let errorOutput = Pipe()
            process.standardInput = input
            process.standardOutput = output
            process.standardError = errorOutput

            try process.run()
            let data = try JSONEncoder().encode(command)
            input.fileHandleForWriting.write(data)
            input.fileHandleForWriting.closeFile()

            let deadline = Date().addingTimeInterval(sessionTimeout)
            while process.isRunning && Date() < deadline {
                try? await Task.sleep(nanoseconds: 100_000_000)
            }
            if process.isRunning {
                process.terminate()
                return AutomationResult(
                    ok: false,
                    provider: command.provider,
                    status: "manual_fallback_required",
                    text: nil,
                    reason: "automation_worker_timeout",
                    captureMethod: nil
                )
            }

            let resultData = output.fileHandleForReading.readDataToEndOfFile()
            do {
                return try JSONDecoder().decode(AutomationResult.self, from: resultData)
            } catch {
                let stdout = String(data: resultData, encoding: .utf8) ?? ""
                let stderrData = errorOutput.fileHandleForReading.readDataToEndOfFile()
                let stderr = String(data: stderrData, encoding: .utf8) ?? ""
                let detail = [stdout, stderr]
                    .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
                    .filter { !$0.isEmpty }
                    .joined(separator: "\n")
                return AutomationResult(
                    ok: false,
                    provider: command.provider,
                    status: "manual_fallback_required",
                    text: nil,
                    reason: detail.isEmpty ? "automation_worker_invalid_json" : String(detail.prefix(1200)),
                    captureMethod: nil
                )
            }
        } catch {
            return AutomationResult(ok: false, provider: command.provider, status: "manual_fallback_required", text: nil, reason: error.localizedDescription, captureMethod: nil)
        }
    }

    func sendSession(_ command: AutomationCommand) async -> AutomationSessionResult {
        do {
            let process = Process()
            
            // Check for bundled frozen binary first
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
            
            if let bundledBinaryURL = bundledBinaryCandidates.first(where: { FileManager.default.fileExists(atPath: $0.path) }) {
                process.executableURL = bundledBinaryURL
                process.arguments = []
            } else if FileManager.default.fileExists(atPath: localVenvPython.path) {
                process.executableURL = localVenvPython
                process.arguments = [workerURL.path]
            } else {
                process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
                process.arguments = ["python3", workerURL.path]
            }

            let input = Pipe()
            let output = Pipe()
            let errorOutput = Pipe()
            process.standardInput = input
            process.standardOutput = output
            process.standardError = errorOutput

            try process.run()
            let data = try JSONEncoder().encode(command)
            input.fileHandleForWriting.write(data)
            input.fileHandleForWriting.closeFile()

            let deadline = Date().addingTimeInterval(sessionTimeout)
            while process.isRunning && Date() < deadline {
                try? await Task.sleep(nanoseconds: 100_000_000)
            }
            if process.isRunning {
                process.terminate()
                return loadPartialSessionResult(for: command, fallbackStatus: "timeout")
                    ?? makeSyntheticSessionError(for: command, detail: "automation_worker_timeout", status: "timeout")
            }

            let resultData = output.fileHandleForReading.readDataToEndOfFile()
            do {
                return try JSONDecoder().decode(AutomationSessionResult.self, from: resultData)
            } catch {
                let stdout = String(data: resultData, encoding: .utf8) ?? ""
                let stderrData = errorOutput.fileHandleForReading.readDataToEndOfFile()
                let stderr = String(data: stderrData, encoding: .utf8) ?? ""
                let detail = [stdout, stderr]
                    .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
                    .filter { !$0.isEmpty }
                    .joined(separator: "\n")
                
                print("Failed decoding session result: \(detail)")
                return makeSyntheticSessionError(for: command, detail: detail)
            }
        } catch {
            return makeSyntheticSessionError(for: command, detail: error.localizedDescription)
        }
    }
}
