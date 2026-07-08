import Foundation

enum AutomationCommandName: String, Codable, Hashable {
    case openProvider = "open_provider"
    case pastePrompt = "paste_prompt"
    case sendPromptAfterApproval = "send_prompt_after_approval"
    case waitForResponse = "wait_for_response"
    case copyLatestResponse = "copy_latest_response"
    case runProbe = "run_probe"
    case healthCheck = "health_check"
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
}

