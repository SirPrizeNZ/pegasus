import Foundation

enum ProviderRegistry {
    static let all: [Provider] = [
        Provider(id: "chatgpt", displayName: "ChatGPT", url: URL(string: "https://chatgpt.com/")!, enabled: true, health: .ready, ruleFileName: "chatgpt.rule.json"),
        Provider(id: "grok", displayName: "Grok", url: URL(string: "https://grok.com/")!, enabled: true, health: .ready, ruleFileName: "grok.rule.json"),
        Provider(id: "gemini", displayName: "Gemini", url: URL(string: "https://gemini.google.com/app")!, enabled: true, health: .ready, ruleFileName: "gemini.rule.json"),
        Provider(id: "claude", displayName: "Claude", url: URL(string: "https://claude.ai/")!, enabled: true, health: .ready, ruleFileName: "claude.rule.json"),
        Provider(id: "zai", displayName: "Z.ai", url: URL(string: "https://chat.z.ai/")!, enabled: true, health: .ready, ruleFileName: "zai.rule.json"),
        Provider(id: "kimi", displayName: "Kimi", url: URL(string: "https://www.kimi.com/")!, enabled: true, health: .manualFallback, ruleFileName: "kimi.rule.json"),
        Provider(id: "deepseek", displayName: "DeepSeek", url: URL(string: "https://chat.deepseek.com/")!, enabled: true, health: .manualFallback, ruleFileName: "deepseek.rule.json"),
        Provider(id: "qwen", displayName: "Qwen", url: URL(string: "https://chat.qwen.ai/")!, enabled: true, health: .ready, ruleFileName: "qwen.rule.json")
    ]

    static func provider(id: Provider.ID) -> Provider? {
        all.first { $0.id == id }
    }
}

