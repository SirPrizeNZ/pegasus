import Foundation
import SwiftUI

@MainActor
final class SessionStore: ObservableObject {
    @Published private(set) var sessions: [CouncilSession] = []
    @Published var selectedSessionID: CouncilSession.ID?
    @Published var loadErrors: [String] = []

    private let storageDirectory: URL
    private let encoder: JSONEncoder
    private let decoder: JSONDecoder

    init(storageDirectory: URL? = nil) {
        let baseDirectory = FileManager.default.temporaryDirectory
            .appendingPathComponent("Pegasus", isDirectory: true)
            .appendingPathComponent("sessions", isDirectory: true)
        self.storageDirectory = storageDirectory ?? baseDirectory

        self.encoder = JSONEncoder()
        self.encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        self.encoder.dateEncodingStrategy = .iso8601

        self.decoder = JSONDecoder()
        self.decoder.dateDecodingStrategy = .iso8601
    }

    var selectedSession: CouncilSession? {
        guard let selectedSessionID else { return sessions.first }
        return sessions.first { $0.id == selectedSessionID }
    }

    func load() async {
        do {
            try FileManager.default.createDirectory(at: storageDirectory, withIntermediateDirectories: true)
            let files = try FileManager.default.contentsOfDirectory(at: storageDirectory, includingPropertiesForKeys: nil)
                .filter { $0.pathExtension == "json" }

            var loaded: [CouncilSession] = []
            var errors: [String] = []
            for file in files {
                do {
                    let data = try Data(contentsOf: file)
                    loaded.append(try decoder.decode(CouncilSession.self, from: data))
                } catch {
                    errors.append("\(file.lastPathComponent): \(error.localizedDescription)")
                }
            }

            sessions = loaded.sorted { $0.updatedAt > $1.updatedAt }
            if let selectedSessionID, !sessions.contains(where: { $0.id == selectedSessionID }) {
                self.selectedSessionID = nil
            }
            loadErrors = errors
        } catch {
            loadErrors = [error.localizedDescription]
        }
    }

    @discardableResult
    func createSession() -> CouncilSession {
        let session = CouncilSession.new()
        sessions.insert(session, at: 0)
        selectedSessionID = session.id
        save(session)
        return session
    }

    func updateSession(_ session: CouncilSession) {
        var updated = session
        updated.updatedAt = Date()

        if let index = sessions.firstIndex(where: { $0.id == updated.id }) {
            sessions[index] = updated
        } else {
            sessions.insert(updated, at: 0)
        }
        save(updated)
    }

    func deleteSession(_ session: CouncilSession) {
        sessions.removeAll { $0.id == session.id }
        if selectedSessionID == session.id {
            selectedSessionID = sessions.first?.id
        }
        try? FileManager.default.removeItem(at: fileURL(for: session.id))
    }

    func binding(for sessionID: CouncilSession.ID) -> Binding<CouncilSession>? {
        guard let index = sessions.firstIndex(where: { $0.id == sessionID }) else { return nil }
        return Binding(
            get: { self.sessions[index] },
            set: { self.updateSession($0) }
        )
    }

    private func save(_ session: CouncilSession) {
        do {
            try FileManager.default.createDirectory(at: storageDirectory, withIntermediateDirectories: true)
            let data = try encoder.encode(session)
            try data.write(to: fileURL(for: session.id), options: .atomic)
        } catch {
            loadErrors = [error.localizedDescription]
        }
    }

    private func fileURL(for sessionID: CouncilSession.ID) -> URL {
        storageDirectory.appendingPathComponent("\(sessionID.uuidString).json")
    }
}
