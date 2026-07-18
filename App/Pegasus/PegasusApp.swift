import AppKit
import SwiftUI

@main
struct PegasusApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate

    var body: some Scene {
        Settings {
            BrowserModeSettingsView()
        }
    }
}

private struct BrowserModeSettingsView: View {
    @AppStorage(AutomationBrowserMode.defaultsKey)
    private var browserMode = AutomationBrowserMode.visibleDiagnostic.rawValue
    @State private var applyStatus: String?

    var body: some View {
        Form {
            Picker("Browser mode", selection: $browserMode) {
                ForEach(AutomationBrowserMode.allCases) { mode in
                    Text(mode.displayName).tag(mode.rawValue)
                }
            }
            .pickerStyle(.radioGroup)

            Text(modeDescription)
            .font(.system(size: 12))
            .foregroundStyle(.secondary)
            .frame(maxWidth: 420, alignment: .leading)

            Button("Apply browser mode now") {
                applyBrowserMode()
            }

            if let applyStatus {
                Text(applyStatus)
                    .font(.system(size: 12))
                    .foregroundStyle(.secondary)
            }
        }
        .padding(24)
        .frame(width: 480)
    }

    private var selectedMode: AutomationBrowserMode {
        if browserMode == "HEADLESS_NORMAL" {
            return .headlessExperimental
        }
        return AutomationBrowserMode(rawValue: browserMode) ?? .visibleDiagnostic
    }

    private var modeDescription: String {
        switch selectedMode {
        case .visibleDiagnostic:
            return "Shows the dedicated signed-in Chrome profile for login repair, fixture capture, and debugging."
        case .hiddenHeaded:
            return "Runs normal headed Chrome and keeps only the dedicated Pegasus window off-screen. This is experimental because macOS retains a small recoverable window edge."
        case .cdpHiddenExperimental:
            return "Runs normal headed Chrome with protocol-hidden provider targets and no browser window. Experimental targets end if the worker connection is lost."
        case .headlessExperimental:
            return "Uses Chrome Headless mode. Retained only for providers proven compatible; no security challenge is bypassed."
        }
    }

    private func applyBrowserMode() {
        applyStatus = "Applying..."
        let mode = selectedMode
        Task {
            let result = await AutomationBridge().send(
                AutomationCommand(
                    command: .setBrowserMode,
                    provider: "",
                    prompt: nil,
                    requiresApproval: false,
                    providers: [],
                    sessionId: nil,
                    promptNodeId: nil,
                    browserMode: mode
                )
            )
            await MainActor.run {
                applyStatus = result.ok
                    ? "\(mode.displayName) is active."
                    : (result.error ?? result.reason ?? "Could not apply browser mode.")
            }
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
