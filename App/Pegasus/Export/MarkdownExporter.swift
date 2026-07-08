import Foundation

struct MarkdownExporter {
    func export(session: CouncilSession) -> String {
        var output: [String] = []
        output.append("# Pegasus Session: \(session.title)")
        output.append("## Providers\n\n\(providerList(session: session))")

        for (idx, node) in session.promptNodes.enumerated() {
            output.append("## Prompt \(idx + 1)\n")
            output.append(node.text.isEmpty ? "_No prompt text._" : "### Prompt Text\n\n\(node.text)")
            output.append("### Responses\n\n\(responses(node: node, session: session, nodeIdx: idx))")
        }

        return output.joined(separator: "\n\n")
    }

    private func providerList(session: CouncilSession) -> String {
        session.selectedProviders.map { providerID in
            "- \(ProviderRegistry.provider(id: providerID)?.displayName ?? providerID)"
        }.joined(separator: "\n")
    }

    private func responses(node: PromptNode, session: CouncilSession, nodeIdx: Int) -> String {
        node.responses.enumerated().map { resIdx, res in
            let name = ProviderRegistry.provider(id: res.providerID)?.displayName ?? res.providerID
            let prefix = "\(nodeIdx + 1)\(indexLetter(resIdx))"
            let text = res.text.trimmingCharacters(in: .whitespacesAndNewlines)
            return "#### \(prefix) \(name)\n\n\(text.isEmpty ? "_Missing response._" : text)"
        }.joined(separator: "\n\n")
    }

    private func indexLetter(_ index: Int) -> String {
        let letters = ["a", "b", "c", "d", "e", "f", "g", "h"]
        return index < letters.count ? letters[index] : "\(index)"
    }
}
