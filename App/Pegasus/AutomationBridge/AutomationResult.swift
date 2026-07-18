import Foundation

struct AutomationResult: Codable, Hashable {
    var ok: Bool
    var provider: String
    var status: String
    var text: String?
    var reason: String?
    var captureMethod: String?
    var promptEchoVerified: Bool?
    var newTurnVerified: Bool?
    var error: String?
}

struct AutomationSessionResult: Codable, Hashable {
    var ok: Bool
    var status: String
    var sessionId: String
    var providers: [String: AutomationResult]
}

struct AutomationProgressEvent: Codable, Hashable {
    var sessionId: String
    var promptNodeId: String
    var provider: String
    var kind: String
    var timestamp: Double
    var text: String?
    var captureMethod: String?
    var newTurnVerified: Bool?
    var status: String?
    var reason: String?
    var error: String?
}
