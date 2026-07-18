import Foundation

enum SessionMode: String, Codable, CaseIterable, Hashable {
    case manual
    case assist
}

enum AutomationMode: String, Codable, CaseIterable, Hashable {
    case stableVisible = "stable_visible"
    case experimentalSilent = "experimental_silent"

    var title: String {
        switch self {
        case .stableVisible: return "Stable Visible Mode"
        case .experimentalSilent: return "Experimental Silent Mode"
        }
    }
}

enum RoundType: String, Codable, CaseIterable, Hashable {
    case independent
    case critique
    case synthesis
    case objection

    var title: String {
        switch self {
        case .independent: return "Independent"
        case .critique: return "Critique"
        case .synthesis: return "Synthesis"
        case .objection: return "Objection"
        }
    }
}

enum RoundStatus: String, Codable, Hashable {
    case notStarted
    case active
    case complete
}

enum CaptureMethod: String, Codable, Hashable {
    case manualPaste
    case clipboard
    case nativeCopyButton
}

enum ProviderHealth: String, Codable, Hashable {
    case ready
    case needsLogin
    case blocked
    case rateLimited
    case copyFailed
    case manualFallback

    var label: String {
        switch self {
        case .ready: return "Ready"
        case .needsLogin: return "Needs login"
        case .blocked: return "Blocked"
        case .rateLimited: return "Rate limited"
        case .copyFailed: return "Copy failed"
        case .manualFallback: return "Manual fallback"
        }
    }
}

struct CouncilSession: Identifiable, Codable, Hashable {
    static let defaultTitle = "Untitled Pegasus"

    var id: UUID
    var title: String
    var selectedProviders: [Provider.ID]
    var mode: SessionMode
    var automationMode: AutomationMode
    var promptNodes: [PromptNode]
    var createdAt: Date
    var updatedAt: Date

    static func new(
        title: String = CouncilSession.defaultTitle,
        providers: [Provider.ID] = ProviderRegistry.all
            .filter(\.enabled)
            .map(\.id)
    ) -> CouncilSession {
        let now = Date()
        return CouncilSession(
            id: UUID(),
            title: title,
            selectedProviders: providers,
            mode: .assist,
            automationMode: .stableVisible,
            promptNodes: [],
            createdAt: now,
            updatedAt: now
        )
    }

    static func inferredTitle(from prompt: String) -> String {
        let words = prompt
            .split(whereSeparator: \.isWhitespace)
            .map(String.init)
        guard !words.isEmpty else { return defaultTitle }
        let prefix = words.prefix(6).joined(separator: " ")
        return words.count > 6 ? "\(prefix)..." : prefix
    }
}

struct Provider: Identifiable, Codable, Hashable {
    var id: String
    var displayName: String
    var url: URL
    var enabled: Bool
    var health: ProviderHealth
    var ruleFileName: String
}

struct PromptNode: Identifiable, Codable, Hashable {
    var id: UUID
    var text: String
    var isFirst: Bool
    var responses: [ProviderResponse]
    // To support tracking which previous responses were injected:
    var injectedResponseIDs: [UUID] = []
    var selectedResponseIDs: [UUID] = []

    enum CodingKeys: String, CodingKey {
        case id, text, isFirst, responses, injectedResponseIDs, selectedResponseIDs
    }

    init(id: UUID, text: String, isFirst: Bool, responses: [ProviderResponse], injectedResponseIDs: [UUID] = [], selectedResponseIDs: [UUID] = []) {
        self.id = id
        self.text = text
        self.isFirst = isFirst
        self.responses = responses
        self.injectedResponseIDs = injectedResponseIDs
        self.selectedResponseIDs = selectedResponseIDs
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decode(UUID.self, forKey: .id)
        text = try container.decode(String.self, forKey: .text)
        isFirst = try container.decode(Bool.self, forKey: .isFirst)
        responses = try container.decode([ProviderResponse].self, forKey: .responses)
        injectedResponseIDs = try container.decodeIfPresent([UUID].self, forKey: .injectedResponseIDs) ?? []
        selectedResponseIDs = try container.decodeIfPresent([UUID].self, forKey: .selectedResponseIDs) ?? responses.map { $0.id }
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(id, forKey: .id)
        try container.encode(text, forKey: .text)
        try container.encode(isFirst, forKey: .isFirst)
        try container.encode(responses, forKey: .responses)
        try container.encode(injectedResponseIDs, forKey: .injectedResponseIDs)
        try container.encode(selectedResponseIDs, forKey: .selectedResponseIDs)
    }
}

enum PromptComposer {
    static func composePrompt(for node: PromptNode, in session: CouncilSession) -> String {
        var suffix = ""
        for id in node.injectedResponseIDs {
            for (nodeIndex, oldNode) in session.promptNodes.enumerated() {
                guard let responseIndex = oldNode.responses.firstIndex(where: { $0.id == id }) else { continue }
                let oldRes = oldNode.responses[responseIndex]
                guard !oldRes.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { continue }
                let label = "\(nodeIndex + 1)\(indexLetter(responseIndex))"
                suffix += "\n\n\(label):\n\(oldRes.text)"
            }
        }
        return node.text + suffix
    }

    private static func indexLetter(_ index: Int) -> String {
        let letters = ["a", "b", "c", "d", "e", "f", "g", "h"]
        return index < letters.count ? letters[index] : "\(index)"
    }
}

struct ProviderResponse: Identifiable, Codable, Hashable {
    var id: UUID = UUID()
    var providerID: Provider.ID
    var text: String
    var capturedAt: Date?
    var captureMethod: CaptureMethod = .manualPaste
    var status: NodeStatus = .pending
    var errorMessage: String? = nil
}

enum NodeStatus: String, Codable, Hashable {
    case pending
    case loading
    case success
    case error
}
