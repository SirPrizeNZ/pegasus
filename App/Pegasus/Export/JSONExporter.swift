import Foundation

struct JSONExporter {
    private let encoder: JSONEncoder = {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        encoder.dateEncodingStrategy = .iso8601
        return encoder
    }()

    func export(session: CouncilSession) throws -> Data {
        try encoder.encode(session)
    }
}

