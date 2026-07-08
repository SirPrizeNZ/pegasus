import Foundation

struct CanvasZoomMath {
    static func transformedViewport(
        scale: CGFloat,
        offset: CGSize,
        anchor: CGPoint,
        magnificationDelta: CGFloat,
        minScale: CGFloat = 0.2,
        maxScale: CGFloat = 3.0
    ) -> (scale: CGFloat, offset: CGSize) {
        let nextScale = min(max(scale * (1.0 + magnificationDelta), minScale), maxScale)
        let contentPoint = CGPoint(
            x: (anchor.x - offset.width) / scale,
            y: (anchor.y - offset.height) / scale
        )

        let nextOffset = CGSize(
            width: anchor.x - contentPoint.x * nextScale,
            height: anchor.y - contentPoint.y * nextScale
        )

        return (nextScale, nextOffset)
    }
}
