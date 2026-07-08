import SwiftUI

enum Colours {
    static let background = Color(hex: "#080808") // Almost pure black
    static let panel = Color(hex: "#101010") // Darker panel
    static let border = Color(hex: "#1A1A1A") // Darker divider/border
    static let mutedText = Color(hex: "#777777") // Soft grey date/details
    static let ready = Color.green.opacity(0.72)
    static let warning = Color.orange
    static let blocked = Color.red.opacity(0.78)
    static let fallback = Color.gray.opacity(0.78)
    static let inputBackground = Color(hex: "#161616") // Contrasting input bg
    static let composerBackground = Color(hex: "#2D2D2D")
    static let primaryText = Color(hex: "#E5E5E5") // Clean soft white text
}

extension Color {
    init(hex: String) {
        let hex = hex.trimmingCharacters(in: CharacterSet.alphanumerics.inverted)
        var int: UInt64 = 0
        Scanner(string: hex).scanHexInt64(&int)
        let a, r, g, b: UInt64
        switch hex.count {
        case 3: // RGB (12-bit)
            (a, r, g, b) = (255, (int >> 8) * 17, (int >> 4 & 0xF) * 17, (int & 0xF) * 17)
        case 6: // RGB (24-bit)
            (a, r, g, b) = (255, int >> 16, int >> 8 & 0xFF, int & 0xFF)
        case 8: // ARGB (32-bit)
            (a, r, g, b) = (int >> 24, int >> 16 & 0xFF, int >> 8 & 0xFF, int & 0xFF)
        default:
            (a, r, g, b) = (255, 0, 0, 0)
        }
        self.init(
            .sRGB,
            red: Double(r) / 255,
            green: Double(g) / 255,
            blue:  Double(b) / 255,
            opacity: Double(a) / 255
        )
    }
}
