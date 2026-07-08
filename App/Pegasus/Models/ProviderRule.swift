import Foundation

struct ProviderRule: Codable, Hashable {
    var provider: String
    var url: String?
    var sourceFile: String?
    var mode: String?
    var input: RuleSection?
    var send: RuleSection?
    var copy: RuleSection?
    var capture: RuleSection?
    var blockers: [String: [String]]?
    var interruptions: [RuleInterruption]?
    var fallback: RuleFallback?

    enum CodingKeys: String, CodingKey {
        case provider
        case url
        case sourceFile = "source_file"
        case mode
        case input
        case send
        case copy
        case capture
        case blockers
        case interruptions
        case fallback
    }
}

struct RuleSection: Codable, Hashable {
    var selectors: [String]?
    var primary: String?
    var fallbacks: [String]?
    var confidence: String?
    var strategy: String?
    var fallback: JSONValue?
    var notes: JSONValue?
}

struct RuleInterruption: Codable, Hashable {
    var name: String
    var action: String?
}

struct RuleFallback: Codable, Hashable {
    var alwaysAvailable: Bool?
    var manual: String?

    enum CodingKeys: String, CodingKey {
        case alwaysAvailable = "always_available"
        case manual
    }
}

enum JSONValue: Codable, Hashable {
    case string(String)
    case bool(Bool)
    case number(Double)
    case array([JSONValue])
    case object([String: JSONValue])
    case null

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() {
            self = .null
        } else if let value = try? container.decode(String.self) {
            self = .string(value)
        } else if let value = try? container.decode(Bool.self) {
            self = .bool(value)
        } else if let value = try? container.decode(Double.self) {
            self = .number(value)
        } else if let value = try? container.decode([JSONValue].self) {
            self = .array(value)
        } else {
            self = .object(try container.decode([String: JSONValue].self))
        }
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .string(let value):
            try container.encode(value)
        case .bool(let value):
            try container.encode(value)
        case .number(let value):
            try container.encode(value)
        case .array(let values):
            try container.encode(values)
        case .object(let value):
            try container.encode(value)
        case .null:
            try container.encodeNil()
        }
    }
}

struct ProviderRuleLoader {
    var directory: URL

    func loadRule(fileName: String) throws -> ProviderRule {
        let data = try Data(contentsOf: directory.appendingPathComponent(fileName))
        return try JSONDecoder().decode(ProviderRule.self, from: data)
    }

    func loadAllRules(for providers: [Provider] = ProviderRegistry.all) -> [String: Result<ProviderRule, Error>] {
        Dictionary(uniqueKeysWithValues: providers.map { provider in
            (provider.id, Result { try loadRule(fileName: provider.ruleFileName) })
        })
    }
}
