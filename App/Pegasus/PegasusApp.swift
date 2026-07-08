import AppKit
import SwiftUI

@main
struct PegasusApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate

    var body: some Scene {
        Settings {
            EmptyView()
        }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private let sessionStore = SessionStore()
    private var window: NSWindow?

    func applicationDidFinishLaunching(_ notification: Notification) {
        showMainWindow()
        Task {
            await sessionStore.load()
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showMainWindow()
        return true
    }

    private func showMainWindow() {
        if window == nil {
            let rootView = AppShellView()
                .environmentObject(sessionStore)

            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 1320, height: 820),
                styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                backing: .buffered,
                defer: false
            )
            window.isReleasedWhenClosed = false
            window.isOpaque = true
            window.backgroundColor = NSColor(calibratedWhite: 0.03, alpha: 1.0)
            window.title = ""
            window.titleVisibility = .hidden
            window.titlebarAppearsTransparent = true
            window.minSize = NSSize(width: 1200, height: 760)
            window.center()
            window.contentViewController = NSHostingController(rootView: rootView)
            self.window = window
        }

        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        
        // Force update tracking areas on the next runloop cycle to fix the hover bug at startup
        DispatchQueue.main.async {
            self.window?.contentView?.window?.recalculateKeyViewLoop()
            self.window?.contentView?.updateTrackingAreas()
        }
    }
}
