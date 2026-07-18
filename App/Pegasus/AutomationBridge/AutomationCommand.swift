import Foundation

enum AutomationBrowserMode: String, Codable, CaseIterable, Identifiable {
    case visibleDiagnostic = "VISIBLE_DIAGNOSTIC"
    case hiddenHeaded = "HIDDEN_HEADED"
    case cdpHiddenExperimental = "CDP_HIDDEN_EXPERIMENTAL"
    case headlessExperimental = "HEADLESS_EXPERIMENTAL"

    static let defaultsKey = "pegasus.browserMode"

    var id: String { rawValue }

    var displayName: String {
        switch self {
        case .visibleDiagnostic: return "Visible diagnostic"
        case .hiddenHeaded: return "Off-screen headed (experimental)"
        case .cdpHiddenExperimental: return "CDP hidden experimental"
        case .headlessExperimental: return "Headless experimental"
        }
    }

    static var selected: AutomationBrowserMode {
        let stored = UserDefaults.standard.string(forKey: defaultsKey)
        if stored == "HEADLESS_NORMAL" {
            return .headlessExperimental
        }
        return AutomationBrowserMode(rawValue: stored ?? "") ?? .visibleDiagnostic
    }
}

enum AutomationCommandName: String, Codable, Hashable {
    case openProvider = "open_provider"
    case pastePrompt = "paste_prompt"
    case sendPromptAfterApproval = "send_prompt_after_approval"
    case waitForResponse = "wait_for_response"
    case copyLatestResponse = "copy_latest_response"
    case runProbe = "run_probe"
    case healthCheck = "health_check"
    case setBrowserMode = "set_browser_mode"
    case runPromptSession = "run_prompt_session"
    case continuePromptSession = "continue_prompt_session"
}

struct AutomationCommand: Codable, Hashable {
    var command: AutomationCommandName
    var provider: Provider.ID
    var prompt: String?
    var requiresApproval: Bool
    var providers: [String]?
    var sessionId: String?
    var promptNodeId: String?
    var browserMode: AutomationBrowserMode?
}
