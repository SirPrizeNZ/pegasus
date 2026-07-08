import AppKit
import SwiftUI

enum Typography {
    static let title: CGFloat = 28
    static let body: CGFloat = 15

    static func responseHeading() -> Font {
        brandFont(
            size: 17,
            relativeTo: .headline,
            soraNames: ["Sora-SemiBold", "Sora SemiBold", "Sora-Bold", "Sora Bold", "Sora"],
            fallbackWeight: .semibold
        )
    }

    static func responseBody() -> Font {
        brandFont(
            size: 15,
            relativeTo: .body,
            soraNames: ["Sora-Regular", "Sora Regular", "Sora-Medium", "Sora Medium", "Sora"],
            fallbackWeight: .regular
        )
    }

    static func responseCompact() -> Font {
        brandFont(
            size: 12.5,
            relativeTo: .callout,
            soraNames: ["Sora-Regular", "Sora Regular", "Sora-Medium", "Sora Medium", "Sora"],
            fallbackWeight: .regular
        )
    }

    static func responseLabel() -> Font {
        brandFont(
            size: 12,
            relativeTo: .caption,
            soraNames: ["Sora-Medium", "Sora Medium", "Sora-SemiBold", "Sora SemiBold", "Sora"],
            fallbackWeight: .medium
        )
    }

    static func responseMono() -> Font {
        .system(size: 12.5, design: .monospaced)
    }

    private static func brandFont(
        size: CGFloat,
        relativeTo textStyle: Font.TextStyle,
        soraNames: [String],
        fallbackWeight: Font.Weight
    ) -> Font {
        if let fontName = soraNames.first(where: { NSFont(name: $0, size: size) != nil }) {
            return .custom(fontName, size: size, relativeTo: textStyle)
        }
        return .system(size: size, weight: fallbackWeight, design: .rounded)
    }
}
