import AppKit
import SwiftUI
import UniformTypeIdentifiers
import Combine

struct AppShellView: View {
    @EnvironmentObject private var sessionStore: SessionStore
    @State private var isSidebarExpanded = false

    var body: some View {
        HStack(spacing: 0) {
            SidebarView(isExpanded: $isSidebarExpanded)
                .frame(width: isExpandedFrame)
                .background(Colours.panel)
                .animation(.spring(response: 0.3, dampingFraction: 0.8), value: isSidebarExpanded)
            
            Divider().background(Colours.border)
            
            ZStack {
                if let selectedID = sessionStore.selectedSessionID,
                   let binding = sessionStore.binding(for: selectedID) {
                    SessionWorkspaceView(session: binding)
                        .id(selectedID) // Force fresh view identity & state reset on session switch
                } else {
                    EmptyWorkspaceView()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Colours.background)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .frame(minWidth: 1200, minHeight: 760)
        .ignoresSafeArea()
        .onAppear {
            isSidebarExpanded = false
        }
    }

    private var isExpandedFrame: CGFloat {
        isSidebarExpanded ? 240 : 64
    }
}

struct HandCursorModifier: ViewModifier {
    func body(content: Content) -> some View {
        content
            .contentShape(Rectangle())
            .onHover { isHover in
                DispatchQueue.main.async {
                    if isHover {
                        NSCursor.pointingHand.set()
                    } else {
                        NSCursor.arrow.set()
                    }
                }
            }
    }
}

struct ResizeCursorModifier: ViewModifier {
    func body(content: Content) -> some View {
        content
            .contentShape(Rectangle())
            .onHover { isHover in
                DispatchQueue.main.async {
                    if isHover {
                        NSCursor.resizeLeftRight.set()
                    } else {
                        NSCursor.arrow.set()
                    }
                }
            }
    }
}

extension View {
    func pointingCursorOnHover(enabled: Bool = true) -> some View {
        if enabled {
            return AnyView(self.modifier(HandCursorModifier()))
        } else {
            return AnyView(self)
        }
    }

    func handCursor(enabled: Bool = true) -> some View {
        if enabled {
            return AnyView(self.modifier(HandCursorModifier()))
        } else {
            return AnyView(self)
        }
    }

    func resizeCursor() -> some View {
        self.modifier(ResizeCursorModifier())
    }
}

extension Image {
    static func resourceImage(name: String) -> Image? {
        guard let url = Bundle.main.url(forResource: name, withExtension: "png"),
              let nsImage = NSImage(contentsOf: url) else {
            return nil
        }
        return Image(nsImage: nsImage)
    }
}

private struct SidebarView: View {
    @EnvironmentObject private var sessionStore: SessionStore
    @Binding var isExpanded: Bool
    @State private var hoverSessionID: UUID?
    @State private var isHoveringLogo = false
    @State private var searchQuery = ""
    @State private var isHoveringNewChat = false
    @State private var isHoveringSearch = false
    @FocusState private var isSearchFocused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Header Row
            HStack {
                if isExpanded {
                    HStack {
                        if let logoImg = Image.resourceImage(name: "logo_lockup_horizontal") {
                            logoImg
                                .resizable()
                                .aspectRatio(contentMode: .fit)
                                .frame(height: 21)
                                .foregroundStyle(.white)
                                .offset(y: 3)
                        } else {
                            Text("Pegasus")
                                .font(.system(size: 16, weight: .bold))
                                .foregroundStyle(Colours.primaryText)
                        }
                    }
                    .contentShape(Rectangle())
                    .onTapGesture {
                        isExpanded.toggle()
                    }
                    .pointingCursorOnHover()

                    Spacer()

                    Image(systemName: "sidebar.left")
                        .foregroundColor(Colours.mutedText)
                        .font(.system(size: 16))
                        .frame(width: 16, height: 16)
                        .contentShape(Rectangle())
                        .onTapGesture {
                            isExpanded.toggle()
                        }
                        .pointingCursorOnHover()
                } else {
                    ZStack {
                        Image(systemName: "sidebar.left")
                            .font(.system(size: 16))
                            .foregroundColor(Colours.mutedText)
                            .frame(width: 16, height: 16)
                            .opacity(isHoveringLogo ? 1 : 0)

                        Group {
                            if let logoMark = Image.resourceImage(name: "logo_mark") {
                                logoMark
                                    .resizable()
                                    .aspectRatio(contentMode: .fit)
                                    .frame(width: 24, height: 24)
                                    .foregroundStyle(.white)
                            } else {
                                Image(systemName: "circle.fill")
                                    .font(.system(size: 24))
                                    .foregroundColor(.white)
                                    .frame(width: 24, height: 24)
                            }
                        }
                        .opacity(isHoveringLogo ? 0 : 1)
                    }
                    .animation(.easeInOut(duration: 0.2), value: isHoveringLogo)
                    .frame(width: 44, height: 44)
                    .frame(maxWidth: .infinity, alignment: .center)
                    .contentShape(Rectangle())
                    .onTapGesture {
                        isExpanded = true
                    }
                    .onHover { isHover in
                        isHoveringLogo = isHover
                    }
                    .pointingCursorOnHover()
                }
            }
            .padding(.top, 52)
            .padding(.bottom, 8)
            .padding(.horizontal, isExpanded ? 16 : 0)
            .frame(height: 88)
            
            // Actions (New Chat, Search) - Refactored to onTapGesture for bulletproof macOS hit-testing
            VStack(spacing: 8) {
                HStack(spacing: isExpanded ? 8 : 0) {
                    Image(systemName: "square.and.pencil")
                        .font(.system(size: 16))
                        .foregroundStyle(Colours.mutedText)
                        .frame(width: 16, height: 16)
                    if isExpanded {
                        Text("New chat")
                            .font(.system(size: 13, weight: .medium))
                            .foregroundStyle(Colours.primaryText)
                            .transition(.opacity)
                    }
                }
                .frame(maxWidth: .infinity, alignment: isExpanded ? .leading : .center)
                .padding(.vertical, 8)
                .padding(.horizontal, isExpanded ? 12 : 0)
                .background(isHoveringNewChat ? Colours.inputBackground : Color.white.opacity(0.0001))
                .contentShape(Rectangle())
                .cornerRadius(6)
                .onTapGesture {
                    _ = sessionStore.createSession()
                }
                .onHover { isHover in
                    isHoveringNewChat = isHover
                }
                .pointingCursorOnHover()

                HStack(spacing: 8) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 16))
                        .foregroundStyle(Colours.mutedText)
                        .frame(width: 16, height: 16)
                    if isExpanded {
                        TextField("", text: $searchQuery, prompt: Text("Search chats").foregroundColor(Colours.mutedText))
                            .textFieldStyle(.plain)
                            .font(.system(size: 13))
                            .foregroundColor(Colours.primaryText)
                            .focused($isSearchFocused)
                        
                        if !searchQuery.isEmpty {
                            Image(systemName: "xmark.circle.fill")
                                .foregroundColor(Colours.mutedText)
                                .font(.system(size: 13))
                                .contentShape(Rectangle())
                                .onTapGesture {
                                    searchQuery = ""
                                }
                                .pointingCursorOnHover()
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: isExpanded ? .leading : .center)
                .padding(.vertical, 8)
                .padding(.horizontal, isExpanded ? 12 : 0)
                .background((isHoveringSearch || isSearchFocused) ? Colours.inputBackground : Color.white.opacity(0.0001))
                .cornerRadius(6)
                .overlay(
                    RoundedRectangle(cornerRadius: 6)
                        .stroke(Color.white.opacity(0.5), lineWidth: isSearchFocused ? 2 : 0)
                        .animation(.easeInOut(duration: 0.15), value: isSearchFocused)
                )
                .contentShape(Rectangle())
                .onTapGesture {
                    if !isExpanded {
                        isExpanded = true
                    } else {
                        isSearchFocused = true
                    }
                }
                .onHover { isHover in
                    isHoveringSearch = isHover
                }
                .pointingCursorOnHover()
            }
            .padding(.horizontal, isExpanded ? 12 : 8)
            .padding(.bottom, 12)

            if isExpanded {
                Divider().background(Colours.border)
                    .transition(.opacity)
                
                Text("Chats")
                    .font(.system(size: 11, weight: .bold))
                    .foregroundStyle(Colours.mutedText)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 12)
                    .transition(.opacity)

                ScrollView {
                    VStack(spacing: 4) {
                        let filteredSessions = sessionStore.sessions.filter { session in
                            searchQuery.isEmpty || session.title.localizedCaseInsensitiveContains(searchQuery)
                        }
                        ForEach(filteredSessions) { session in
                            HStack {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(session.title.isEmpty ? CouncilSession.defaultTitle : session.title)
                                        .font(.system(size: 13, weight: .medium))
                                        .foregroundStyle(sessionStore.selectedSessionID == session.id ? Colours.primaryText : Colours.mutedText)
                                        .lineLimit(1)
                                        .truncationMode(.tail)
                                    Text(session.updatedAt, style: .date)
                                        .font(.system(size: 11))
                                        .foregroundStyle(Colours.mutedText)
                                }
                                Spacer()
                                if hoverSessionID == session.id {
                                    Image(systemName: "trash")
                                        .foregroundColor(.red.opacity(0.8))
                                        .contentShape(Rectangle())
                                        .onTapGesture {
                                            sessionStore.deleteSession(session)
                                        }
                                        .pointingCursorOnHover()
                                }
                            }
                            .padding(.vertical, 8)
                            .padding(.horizontal, 12)
                            .background(sessionStore.selectedSessionID == session.id ? Colours.inputBackground : Color.clear)
                            .cornerRadius(6)
                            .contentShape(Rectangle())
                            .onTapGesture {
                                sessionStore.selectedSessionID = session.id
                            }
                            .onHover { isHover in
                                hoverSessionID = isHover ? session.id : nil
                                DispatchQueue.main.async {
                                    if isHover {
                                        NSCursor.pointingHand.set()
                                    } else {
                                        NSCursor.arrow.set()
                                    }
                                }
                            }
                        }
                    }
                    .padding(.horizontal, 8)
                }
                .transition(.opacity)
            } else {
                Spacer()
                // Clicking anywhere on collapsed nav background expands it
                Color.clear
                    .contentShape(Rectangle())
                    .onTapGesture {
                        isExpanded = true
                    }
                    .pointingCursorOnHover()
            }
        }
        .contentShape(Rectangle())
        .onTapGesture {
            NSApp.keyWindow?.makeFirstResponder(nil)
        }
    }
}

class WindowPositionTracker: ObservableObject {
    @Published var position: CGPoint = .zero
    private var cancellables = Set<AnyCancellable>()

    init() {
        let center = NotificationCenter.default
        
        // Listen to all movement/resizing/focus events to capture every frame smoothly
        Publishers.Merge4(
            center.publisher(for: NSWindow.didMoveNotification),
            center.publisher(for: NSWindow.didResizeNotification),
            center.publisher(for: NSWindow.didBecomeKeyNotification),
            center.publisher(for: NSWindow.didChangeScreenNotification)
        )
        .compactMap { $0.object as? NSWindow }
        .sink { [weak self] window in
            self?.position = CGPoint(x: window.frame.origin.x, y: window.frame.origin.y)
        }
        .store(in: &cancellables)
            
        DispatchQueue.main.async { [weak self] in
            if let window = NSApp.keyWindow ?? NSApp.windows.first {
                self?.position = CGPoint(x: window.frame.origin.x, y: window.frame.origin.y)
            }
        }
    }
}

private struct EmptyWorkspaceView: View {
    @EnvironmentObject private var sessionStore: SessionStore

    var body: some View {
        VStack(spacing: 24) {
            ZStack {
                if let logo = Image.resourceImage(name: "logo_lockup_stacked") {
                    logo
                        .resizable()
                        .aspectRatio(contentMode: .fit)
                        .foregroundStyle(.white)
                } else {
                    Text("Pegasus")
                        .font(.largeTitle.bold())
                        .foregroundStyle(Colours.primaryText)
                }
            }
            .frame(width: 280, height: 180) // Optimized for centered stacked logo lockup
            
            Text("Start session")
                .font(.system(size: 15, weight: .semibold))
                .foregroundStyle(Color.black)
                .padding(.horizontal, 22)
                .padding(.vertical, 11)
                .background(Color.white)
                .clipShape(Capsule())
                .contentShape(Capsule())
                .onTapGesture {
                    _ = sessionStore.createSession()
                }
                .pointingCursorOnHover()
            
            if !sessionStore.sessions.isEmpty {
                VStack(alignment: .center, spacing: 12) {
                    Text("History")
                        .font(.system(size: 11, weight: .bold))
                        .foregroundStyle(Colours.mutedText)
                        .padding(.top, 16)
                        .frame(maxWidth: .infinity, alignment: .center)
                    
                    ScrollView {
                        VStack(spacing: 8) {
                            ForEach(sessionStore.sessions.prefix(5)) { session in
                                HStack {
                                    Text(session.title.isEmpty ? CouncilSession.defaultTitle : session.title)
                                        .font(.system(size: 13, weight: .medium))
                                        .foregroundStyle(Colours.primaryText)
                                        .lineLimit(1)
                                        .truncationMode(.tail)
                                    Spacer()
                                    Text(session.updatedAt, style: .date)
                                        .font(.system(size: 11))
                                        .foregroundStyle(Colours.mutedText)
                                }
                                .padding(.vertical, 6)
                                .padding(.horizontal, 12)
                                .background(Colours.panel)
                                .cornerRadius(6)
                                .contentShape(Rectangle())
                                .onTapGesture {
                                    sessionStore.selectedSessionID = session.id
                                }
                                .pointingCursorOnHover()
                            }
                        }
                    }
                    .frame(maxHeight: 180)
                }
                .frame(width: 320)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

private struct SessionWorkspaceView: View {
    @EnvironmentObject private var sessionStore: SessionStore
    @Binding var session: CouncilSession
    @State private var activeResponseID: UUID?
    @State private var canvasOffset: CGSize = .zero
    @State private var zoomScale: CGFloat = 1.0
    @StateObject private var providerRemovalUndo = ProviderRemovalUndoTracker()
    
    @State private var leftPanelWidth: CGFloat = 450
    @State private var dragStartWidth: CGFloat = 450
    @State private var isHoveringResizeDivider = false
    @State private var isResizingDivider = false

    @State private var promptText: String = ""
    @State private var providerSelectionUndoStack: [[Provider.ID]] = []

    private let composerLeadingPadding: CGFloat = 24
    private let composerTrailingPadding: CGFloat = 16

    var body: some View {
        HStack(spacing: 0) {
            // LEFT SIDE: Conversation Feed & Floating Input Field
            ZStack(alignment: .bottom) {
                ConversationFeedView(session: $session, activeResponseID: $activeResponseID)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                let inputHeight = estimatedComposerHeight(for: promptText)
                PromptInputView(
                    session: $session,
                    activeResponseID: $activeResponseID,
                    promptText: $promptText,
                    availableWidth: leftPanelWidth - composerLeadingPadding - composerTrailingPadding,
                    onRemoveProvider: removeProviderWithUndo,
                    onSend: {}
                )
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.leading, composerLeadingPadding)
                .padding(.trailing, composerTrailingPadding)
                .padding(.bottom, 16)
                .frame(height: inputHeight, alignment: .bottom)
                .animation(.none, value: promptText)
            }
            .background(Colours.background)
            .frame(width: leftPanelWidth)
            
            // Resizable separator
            ZStack {
                Rectangle()
                    .fill(Color.white.opacity(0.0001))
                    .frame(width: 18)

                Rectangle()
                    .fill(resizeDividerColor)
                    .frame(width: 4)
            }
                .frame(width: 18)
                .contentShape(Rectangle())
                .resizeCursor()
                .onHover { isHover in
                    isHoveringResizeDivider = isHover
                }
                .gesture(
                    DragGesture(minimumDistance: 0)
                        .onChanged { value in
                            isResizingDivider = true
                            let newWidth = dragStartWidth + value.translation.width
                            leftPanelWidth = max(320, min(800, newWidth))
                        }
                        .onEnded { _ in
                            dragStartWidth = leftPanelWidth
                            isResizingDivider = false
                        }
                )
            
            // RIGHT SIDE: Flowchart Canvas
            FlowCanvasView(
                session: $session,
                activeResponseID: $activeResponseID,
                offset: $canvasOffset,
                zoomScale: $zoomScale,
                promptDraft: $promptText,
                onRemoveProvider: removeProviderWithUndo,
                isResizingPanels: isResizingDivider
            )
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .clipped()
        }
        .onAppear {
            providerRemovalUndo.onUndo = performProviderUndo
            if activeResponseID == nil {
                activeResponseID = session.promptNodes.last?.responses.first?.id
            }
        }
    }

    private func estimatedComposerHeight(for text: String) -> CGFloat {
        let minHeight: CGFloat = 100
        let maxHeight: CGFloat = 320
        let width = max(200, leftPanelWidth - composerLeadingPadding - composerTrailingPadding - 20)
        let sampleText = text.isEmpty ? " " : text
        let attributes: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: 13)
        ]
        let rect = (sampleText as NSString).boundingRect(
            with: CGSize(width: width, height: .greatestFiniteMagnitude),
            options: [.usesLineFragmentOrigin, .usesFontLeading],
            attributes: attributes,
            context: nil
        )
        let contentHeight = ceil(rect.height) + 58
        return min(max(minHeight, contentHeight), maxHeight)
    }

    private var resizeDividerColor: Color {
        (isHoveringResizeDivider || isResizingDivider) ? Color.white.opacity(0.4) : Colours.border
    }

    private func removeProviderWithUndo(_ providerID: Provider.ID) {
        guard session.selectedProviders.contains(providerID) else { return }
        providerSelectionUndoStack.append(session.selectedProviders)
        session.selectedProviders.removeAll { $0 == providerID }
        sessionStore.updateSession(session)
    }

    private func performProviderUndo() {
        guard let previousProviders = providerSelectionUndoStack.popLast() else { return }
        session.selectedProviders = previousProviders
        sessionStore.updateSession(session)
    }
}

private struct ConversationFeedView: View {
    @EnvironmentObject private var sessionStore: SessionStore
    @Binding var session: CouncilSession
    @Binding var activeResponseID: UUID?
    
    private let indexLetters = ["a","b","c","d","e","f","g","h"]
    private let feedLeadingPadding: CGFloat = 24
    private let feedTrailingPadding: CGFloat = 16

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView(.vertical, showsIndicators: false) {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if session.promptNodes.isEmpty {
                        emptyState
                    } else {
                        ForEach(0..<session.promptNodes.count, id: \.self) { nodeIdx in
                            promptSection(nodeIdx: nodeIdx, node: session.promptNodes[nodeIdx])
                        }
                    }
                }
                .padding(.leading, feedLeadingPadding)
                .padding(.trailing, feedTrailingPadding)
                .padding(.top, 24)
                .padding(.bottom, 170)
            }
            .onChange(of: session.promptNodes) { nodes in
                // Auto-scroll to latest newly-completed response
                if let lastNode = nodes.last,
                   let lastDoneID = lastNode.responses.last(where: { $0.status == .success })?.id {
                    withAnimation(.easeOut(duration: 0.3)) {
                        proxy.scrollTo(lastDoneID, anchor: .bottom)
                    }
                }
            }
            .onChange(of: activeResponseID) { responseID in
                guard let responseID else { return }
                withAnimation(.easeOut(duration: 0.2)) {
                    proxy.scrollTo(responseID, anchor: .center)
                }
            }
        }
        .background(Colours.background)
        .contentShape(Rectangle())
        .onTapGesture {
            NSApp.keyWindow?.makeFirstResponder(nil)
        }
    }
    
    private var emptyState: some View {
        VStack(spacing: 10) {
            Spacer().frame(height: 60)
        }
        .frame(maxWidth: .infinity)
    }
    
    @ViewBuilder
    private func promptSection(nodeIdx: Int, node: PromptNode) -> some View {
        let responses = node.responses
        let allSelected = !responses.isEmpty && responses.allSatisfy { node.selectedResponseIDs.contains($0.id) }
        let someSelected = responses.contains { node.selectedResponseIDs.contains($0.id) } && !allSelected
        
        VStack(alignment: .leading, spacing: 0) {
            // Section divider between prompt rounds
            if nodeIdx > 0 {
                Divider()
                    .background(Colours.border)
                    .padding(.vertical, 14)
            }
            
            HStack(spacing: 8) {
                Image(systemName: allSelected ? "checkmark.square.fill" : (someSelected ? "minus.square.fill" : "square"))
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(allSelected || someSelected ? Colours.primaryText : Colours.mutedText)
                    .frame(width: 20, height: 20)
                    .contentShape(Rectangle())
                    .onTapGesture {
                        toggleAllResponses(nodeId: node.id)
                    }
                    .pointingCursorOnHover()

                Text("Prompt \(nodeIdx + 1)")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(Colours.mutedText)

                Spacer()
            }
            .padding(.bottom, 4)
            
            Text(node.text)
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(Colours.primaryText)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, responses.isEmpty ? 0 : 14)
            
            // Stacked response rows — all responses (loading, success, error)
            VStack(alignment: .leading, spacing: 10) {
                ForEach(responses) { res in
                    let resIdx = node.responses.firstIndex(where: { $0.id == res.id }) ?? 0
                    let label = "\(nodeIdx + 1)\(resIdx < indexLetters.count ? indexLetters[resIdx] : "\(resIdx)")"
                    let isActive = activeResponseID == res.id
                    let providerName = ProviderRegistry.provider(id: res.providerID)?.displayName ?? res.providerID
                    let isSelected = node.selectedResponseIDs.contains(res.id)
                    
                    responseRow(
                        id: res.id,
                        label: label,
                        providerName: providerName,
                        text: res.text,
                        status: res.status,
                        errorMessage: res.errorMessage,
                        isActive: isActive,
                        isSelected: isSelected,
                        responseIndex: resIdx,
                        onToggleSelection: {
                            toggleResponseSelection(nodeId: node.id, responseId: res.id)
                        }
                    )
                    .id(res.id)
                    .onTapGesture {
                        activeResponseID = res.id
                        NSApp.keyWindow?.makeFirstResponder(nil)
                    }
                    .pointingCursorOnHover()
                }
            }
        }
    }
    
    @ViewBuilder
    private func responseRow(id: UUID, label: String, providerName: String, text: String, status: NodeStatus, errorMessage: String?, isActive: Bool, isSelected: Bool, responseIndex: Int, onToggleSelection: @escaping () -> Void) -> some View {
        HStack(alignment: .top, spacing: 0) {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 6) {
                    Image(systemName: isSelected ? "checkmark.square.fill" : "square")
                        .font(.system(size: 16, weight: .semibold))
                        .foregroundStyle(isSelected ? Colours.primaryText : Colours.mutedText)
                        .frame(width: 20, height: 20)
                        .contentShape(Rectangle())
                        .onTapGesture {
                            onToggleSelection()
                        }
                        .pointingCursorOnHover()
                    
                    // Index badge matching the canvas label
                    Text(label)
                        .font(.system(size: 9, weight: .bold))
                        .foregroundStyle(status == .success ? Color.black : Colours.primaryText)
                        .frame(width: 20, height: 20)
                        .background(Circle().fill(status == .success ? Color.green.opacity(0.9) : Color.white.opacity(0.12)))
                    
                    Text(providerName)
                        .font(Typography.responseLabel())
                        .foregroundStyle(isSelected ? Colours.primaryText : Colours.mutedText)

                    Spacer()
                }
                
                if !text.isEmpty {
                    MarkdownResponseText(text: text, isActive: isActive, isSelected: isSelected)
                        .animation(.easeInOut(duration: 0.2), value: isSelected)
                } else if status == .loading {
                    Text(errorMessage ?? "Thinking...")
                        .font(.system(size: 13).italic())
                        .foregroundStyle(isSelected ? Colours.primaryText : Colours.mutedText)
                } else if status == .error {
                    Text(errorMessage ?? "Failed to capture response.")
                        .font(.system(size: 13).italic())
                        .foregroundStyle(Color.orange.opacity(0.85))
                } else {
                    Text("Waiting...")
                        .font(.system(size: 13).italic())
                        .foregroundStyle(isSelected ? Colours.primaryText : Colours.mutedText)
                }
            }
        }
        .padding(16)
        .background(
            RoundedRectangle(cornerRadius: 8)
                .fill(isSelected ? Colours.inputBackground : Colours.inputBackground.opacity(0.45))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .stroke(isActive ? Colours.border : (isSelected ? Colours.border.opacity(0.7) : Color.clear), lineWidth: 1)
        )
        .contentShape(Rectangle())
        .pointingCursorOnHover()
        .opacity(isActive || isSelected || !text.isEmpty || status == .loading || status == .error ? 1.0 : 0.4)
        .offset(x: isActive || !text.isEmpty || status == .loading || status == .error ? 0 : -8)
        .animation(.easeOut(duration: 0.35).delay(Double(responseIndex) * 0.08), value: isSelected)
    }

    private func toggleResponseSelection(nodeId: UUID, responseId: UUID) {
        guard let nodeIndex = session.promptNodes.firstIndex(where: { $0.id == nodeId }) else { return }
        if session.promptNodes[nodeIndex].selectedResponseIDs.contains(responseId) {
            session.promptNodes[nodeIndex].selectedResponseIDs.removeAll { $0 == responseId }
        } else {
            session.promptNodes[nodeIndex].selectedResponseIDs.append(responseId)
        }
        sessionStore.updateSession(session)
    }

    private func toggleAllResponses(nodeId: UUID) {
        guard let nodeIndex = session.promptNodes.firstIndex(where: { $0.id == nodeId }) else { return }
        let responseIDs = session.promptNodes[nodeIndex].responses.map { $0.id }
        let allSelected = !responseIDs.isEmpty && responseIDs.allSatisfy { session.promptNodes[nodeIndex].selectedResponseIDs.contains($0) }
        session.promptNodes[nodeIndex].selectedResponseIDs = allSelected ? [] : responseIDs
        sessionStore.updateSession(session)
    }
}


            
private struct PromptTextView: NSViewRepresentable {
    @Binding var text: String
    @Binding var isFocused: Bool
    let onSubmit: () -> Void

    func makeCoordinator() -> Coordinator {
        Coordinator(text: $text, isFocused: $isFocused, onSubmit: onSubmit)
    }

    func makeNSView(context: Context) -> NSScrollView {
        let scrollView = PromptNSScrollView()
        scrollView.drawsBackground = false
        scrollView.hasVerticalScroller = false
        scrollView.hasHorizontalScroller = false
        scrollView.borderType = .noBorder
        scrollView.autohidesScrollers = true
        scrollView.onFocus = {
            context.coordinator.isFocused = true
        }

        let textView = PromptNSTextView()
        textView.delegate = context.coordinator
        textView.drawsBackground = false
        textView.textColor = NSColor(Colours.primaryText)
        textView.insertionPointColor = .white
        textView.font = .systemFont(ofSize: 13)
        textView.isRichText = false
        textView.isAutomaticQuoteSubstitutionEnabled = false
        textView.isAutomaticDashSubstitutionEnabled = false
        textView.isAutomaticTextReplacementEnabled = false
        textView.allowsUndo = true
        textView.textContainerInset = .zero
        textView.textContainer?.lineFragmentPadding = 0
        textView.textContainer?.widthTracksTextView = true
        textView.textContainer?.heightTracksTextView = false
        textView.minSize = NSSize(width: 0, height: 0)
        textView.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.autoresizingMask = [.width]
        textView.string = text
        textView.onSubmit = onSubmit
        textView.onFocus = {
            context.coordinator.isFocused = true
        }

        scrollView.documentView = textView
        context.coordinator.textView = textView
        return scrollView
    }

    func updateNSView(_ scrollView: NSScrollView, context: Context) {
        guard let textView = scrollView.documentView as? PromptNSTextView else { return }
        textView.onSubmit = onSubmit
        if textView.string != text {
            textView.string = text
        }
        if isFocused, textView.window?.firstResponder !== textView {
            DispatchQueue.main.async {
                textView.window?.makeFirstResponder(textView)
            }
        }
    }

    final class Coordinator: NSObject, NSTextViewDelegate {
        @Binding var text: String
        @Binding var isFocused: Bool
        let onSubmit: () -> Void
        weak var textView: NSTextView?

        init(text: Binding<String>, isFocused: Binding<Bool>, onSubmit: @escaping () -> Void) {
            _text = text
            _isFocused = isFocused
            self.onSubmit = onSubmit
        }

        func textDidChange(_ notification: Notification) {
            guard let textView = notification.object as? NSTextView else { return }
            text = textView.string
        }

        func textDidBeginEditing(_ notification: Notification) {
            isFocused = true
        }

        func textDidEndEditing(_ notification: Notification) {
            isFocused = false
        }
    }
}

private final class PromptNSTextView: NSTextView {
    var onSubmit: (() -> Void)?
    var onFocus: (() -> Void)?

    override func mouseDown(with event: NSEvent) {
        onFocus?()
        super.mouseDown(with: event)
    }

    override func keyDown(with event: NSEvent) {
        if event.keyCode == 36 || event.keyCode == 76 {
            if event.modifierFlags.contains(.shift) {
                insertNewline(nil)
            } else {
                onSubmit?()
            }
            return
        }
        super.keyDown(with: event)
    }
}

private final class PromptNSScrollView: NSScrollView {
    var onFocus: (() -> Void)?

    override func mouseDown(with event: NSEvent) {
        onFocus?()
        window?.makeFirstResponder(self)
        super.mouseDown(with: event)
    }
}

private final class ProviderRemovalUndoTracker: ObservableObject {
    var onUndo: (() -> Void)?
    private var localMonitor: Any?

    init() {
        localMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
            guard let self else { return event }
            let isUndoShortcut = event.charactersIgnoringModifiers?.lowercased() == "z" &&
                (event.modifierFlags.contains(.command) || event.modifierFlags.contains(.control))
            guard isUndoShortcut else { return event }

            if let window = event.window,
               let responder = window.firstResponder,
               responder.isKind(of: NSClassFromString("NSTextView")!) {
                return event
            }

            self.onUndo?()
            return nil
        }
    }

    deinit {
        if let localMonitor {
            NSEvent.removeMonitor(localMonitor)
        }
    }
}

private struct PromptInputView: View {
    @Binding var session: CouncilSession
    @Binding var activeResponseID: UUID?
    @Binding var promptText: String
    let availableWidth: CGFloat
    let onRemoveProvider: (Provider.ID) -> Void
    var onSend: () -> Void
    @State private var isFocused: Bool = false
    @State private var activeRunTask: Task<Void, Never>?
    @State private var activeRunNodeID: UUID?
    private let composerInset: CGFloat = 16
    private let maxEditorHeight: CGFloat = 214

    private var measuredEditorHeight: CGFloat {
        let horizontalPadding: CGFloat = composerInset * 2
        let verticalPadding: CGFloat = 18
        let font = NSFont.systemFont(ofSize: 13)
        let width = max(120, availableWidth - horizontalPadding)
        let sampleText = promptText.isEmpty ? " " : promptText
        let rect = (sampleText as NSString).boundingRect(
            with: CGSize(width: width, height: .greatestFiniteMagnitude),
            options: [.usesLineFragmentOrigin, .usesFontLeading],
            attributes: [.font: font],
            context: nil
        )
        return max(42, ceil(rect.height) + verticalPadding)
    }

    private var editorHeight: CGFloat {
        min(maxEditorHeight, measuredEditorHeight)
    }

    private var shouldShowEditorFade: Bool {
        measuredEditorHeight > maxEditorHeight
    }

    var body: some View {
        VStack(spacing: 0) {
            ZStack {
                PromptTextView(
                    text: $promptText,
                    isFocused: $isFocused,
                    onSubmit: sendPrompt
                )
                .frame(height: editorHeight)

                if shouldShowEditorFade {
                    VStack(spacing: 0) {
                        LinearGradient(
                            colors: [Colours.composerBackground, Colours.composerBackground.opacity(0)],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                        .frame(height: 14)

                        Spacer(minLength: 0)

                        LinearGradient(
                            colors: [Colours.composerBackground.opacity(0), Colours.composerBackground],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                        .frame(height: 18)
                    }
                    .allowsHitTesting(false)
                }
            }
            .padding(.top, composerInset)
            .padding(.horizontal, composerInset)
            .padding(.bottom, 12)
            
            HStack(spacing: 0) {
                // Models queried selection chips
                ZStack(alignment: .trailing) {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            ForEach(session.selectedProviders, id: \.self) { providerID in
                                ChipView(title: ProviderRegistry.provider(id: providerID)?.displayName ?? providerID) {
                                    onRemoveProvider(providerID)
                                }
                            }
                            
                            if session.selectedProviders.count < ProviderRegistry.all.count {
                                Menu {
                                    Button("All") {
                                        session.selectedProviders = ProviderRegistry.all.map(\.id)
                                    }
                                    ForEach(ProviderRegistry.all.filter { !session.selectedProviders.contains($0.id) }) { provider in
                                        Button(provider.displayName) {
                                            session.selectedProviders.append(provider.id)
                                        }
                                    }
                                } label: {
                                    HStack(spacing: 2) {
                                        Image(systemName: "plus")
                                        Text("Add")
                                    }
                                    .font(.system(size: 11, weight: .medium))
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 4)
                                    .background(Color.white.opacity(0.18))
                                    .cornerRadius(12)
                                }
                                .buttonStyle(.plain)
                                .pointingCursorOnHover()
                            }
                        }
                        .padding(.trailing, composerInset)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    
                    // Smooth gradient transition to background color
                    LinearGradient(
                        gradient: Gradient(colors: [Colours.composerBackground.opacity(0), Colours.composerBackground]),
                        startPoint: .leading,
                        endPoint: .trailing
                    )
                    .frame(width: 36)
                    .allowsHitTesting(false)
                }
                
                let isRunning = activeRunTask != nil
                let isDisabled = !isRunning && (
                    promptText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ||
                    session.selectedProviders.isEmpty
                )
                Button(action: isRunning ? stopPrompt : sendPrompt) {
                    Image(systemName: isRunning ? "stop.fill" : "arrow.up")
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundColor(.black)
                }
                .accessibilityLabel(isRunning ? "Stop" : "Send")
                .buttonStyle(.plain)
                .frame(width: 32, height: 32)
                .background(Color.white)
                .clipShape(RoundedRectangle(cornerRadius: 9))
                .opacity(isDisabled ? 0.35 : 1.0)
                .disabled(isDisabled)
                .pointingCursorOnHover(enabled: !isDisabled)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, composerInset)
            .padding(.bottom, composerInset)
            .background(Colours.composerBackground)
        }
        .background(Colours.composerBackground)
        .cornerRadius(12)
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.white.opacity(0.5), lineWidth: isFocused ? 2 : 0)
                .animation(.easeInOut(duration: 0.15), value: isFocused)
        )
        .contentShape(RoundedRectangle(cornerRadius: 12))
        .onTapGesture {
            isFocused = true
        }
        .onAppear {
            isFocused = false
        }
    }

    private func sendPrompt() {
        let cleanPrompt = promptText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard activeRunTask == nil,
              !cleanPrompt.isEmpty,
              !session.selectedProviders.isEmpty else { return }
        if session.promptNodes.isEmpty || session.title.isEmpty || session.title == CouncilSession.defaultTitle {
            session.title = CouncilSession.inferredTitle(from: cleanPrompt)
        }
        
        // Build new prompt node
        var newNode = PromptNode(
            id: UUID(),
            text: cleanPrompt,
            isFirst: session.promptNodes.filter({ !$0.text.isEmpty }).isEmpty,
            responses: []
        )
        
        // Inject only successful outputs from the most recent prompt node as context for the next round.
        if let lastNode = session.promptNodes.last {
            newNode.injectedResponseIDs = lastNode.responses
                .filter { response in
                    lastNode.selectedResponseIDs.contains(response.id) &&
                    response.status == .success &&
                    !response.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                }
                .map(\.id)
        }
        
        // Spawn responses as pending
        for providerID in session.selectedProviders {
            let res = ProviderResponse(
                id: UUID(),
                providerID: providerID,
                text: "",
                status: .pending
            )
            newNode.responses.append(res)
        }
        newNode.selectedResponseIDs = newNode.responses.map { $0.id }
        
        session.promptNodes.append(newNode)
        promptText = ""
        onSend()

        let nodeId = newNode.id
        let selectedList = session.selectedProviders
        let bridge = AutomationBridge()
        bridge.resetSessionCancellation(sessionId: nodeId.uuidString)
        activeRunNodeID = nodeId
        let progressTask = startLiveProgressMonitor(nodeId: nodeId, providers: selectedList)
        
        activeRunTask = Task {
            let finalPrompt = PromptComposer.composePrompt(for: newNode, in: session)
            let command = AutomationCommand(
                command: .runPromptSession,
                provider: "",
                prompt: finalPrompt,
                requiresApproval: false,
                providers: selectedList,
                sessionId: nodeId.uuidString,
                promptNodeId: nodeId.uuidString,
                browserMode: AutomationBrowserMode.selected
            )
            
            let sessionResult = await bridge.sendSession(command)
            progressTask.cancel()
            
            await MainActor.run {
                if self.activeRunNodeID == nodeId {
                    self.activeRunTask = nil
                    self.activeRunNodeID = nil
                }
                guard let currentNIdx = self.session.promptNodes.firstIndex(where: { $0.id == nodeId }) else { return }
                
                for rIdx in 0..<self.session.promptNodes[currentNIdx].responses.count {
                    let res = self.session.promptNodes[currentNIdx].responses[rIdx]
                    let providerID = res.providerID

                    if res.status == .success {
                        continue
                    }
                    
                    if let providerRes = sessionResult.providers[providerID] {
                        let isSuccess = providerRes.ok && 
                            (providerRes.text?.isEmpty == false) && 
                            (providerRes.newTurnVerified == true)
                        
                        if isSuccess, let text = providerRes.text {
                            self.session.promptNodes[currentNIdx].responses[rIdx].text = text
                            self.session.promptNodes[currentNIdx].responses[rIdx].status = .success
                            self.session.promptNodes[currentNIdx].responses[rIdx].capturedAt = Date()
                        self.session.promptNodes[currentNIdx].responses[rIdx].captureMethod = .nativeCopyButton
                            self.activeResponseID = res.id
                        } else {
                            self.session.promptNodes[currentNIdx].responses[rIdx].status = .error
                            
                            let errorMsg: String
                            if providerRes.status == "login_required" || providerRes.reason == "login_required" {
                                errorMsg = "Login Required: Please log in to \(providerID.capitalized) in the browser window, then click Retry."
                            } else if providerRes.newTurnVerified == false {
                                errorMsg = "Stale response detected - captured text existed before prompt was sent"
                            } else if providerRes.promptEchoVerified == false {
                                errorMsg = "Prompt echo not verified - prompt may not have been submitted"
                            } else {
                                errorMsg = providerRes.error ?? providerRes.reason ?? "Automation failed"
                            }
                            self.session.promptNodes[currentNIdx].responses[rIdx].errorMessage = errorMsg
                        }
                    } else {
                        self.session.promptNodes[currentNIdx].responses[rIdx].status = .error
                        self.session.promptNodes[currentNIdx].responses[rIdx].errorMessage = "Automation failed at session preflight."
                    }
                }
            }
        }
    }

    private func stopPrompt() {
        guard let activeRunNodeID else { return }
        AutomationBridge().cancelSession(sessionId: activeRunNodeID.uuidString)
    }
    
    private func startLiveProgressMonitor(nodeId: UUID, providers: [String]) -> Task<Void, Never> {
        let eventsURL = AutomationBridge().sessionEventsURL(sessionId: nodeId.uuidString)
        return Task {
            var seenLineCount = 0
            while !Task.isCancelled {
                if let data = try? Data(contentsOf: eventsURL),
                   let content = String(data: data, encoding: .utf8) {
                    let lines = content.split(whereSeparator: \.isNewline)
                    if seenLineCount < lines.count {
                        for line in lines[seenLineCount...] {
                            guard let lineData = String(line).data(using: .utf8),
                                  let event = try? JSONDecoder().decode(AutomationProgressEvent.self, from: lineData),
                                  event.promptNodeId == nodeId.uuidString,
                                  providers.contains(event.provider) else {
                                continue
                            }

                            await MainActor.run {
                                applyLiveProgressEvent(event, nodeId: nodeId)
                            }
                        }
                        seenLineCount = lines.count
                    }
                }
                try? await Task.sleep(nanoseconds: 250_000_000)
            }
        }
    }

    @MainActor
    private func applyLiveProgressEvent(_ event: AutomationProgressEvent, nodeId: UUID) {
        guard let nodeIndex = session.promptNodes.firstIndex(where: { $0.id == nodeId }) else { return }
        guard let responseIndex = session.promptNodes[nodeIndex].responses.firstIndex(where: { $0.providerID == event.provider }) else { return }

        let currentStatus = session.promptNodes[nodeIndex].responses[responseIndex].status
        guard currentStatus != .success, currentStatus != .error else { return }

        if event.kind == "provider_failed" {
            session.promptNodes[nodeIndex].responses[responseIndex].status = .error
            session.promptNodes[nodeIndex].responses[responseIndex].errorMessage =
                event.error ?? event.reason ?? "Provider preflight failed."
            return
        }

        if event.kind == "response_captured",
           let text = event.text,
           !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
           event.newTurnVerified == true {
            session.promptNodes[nodeIndex].responses[responseIndex].text = text
            session.promptNodes[nodeIndex].responses[responseIndex].status = .success
            session.promptNodes[nodeIndex].responses[responseIndex].capturedAt = Date()
            session.promptNodes[nodeIndex].responses[responseIndex].captureMethod = .nativeCopyButton
            session.promptNodes[nodeIndex].responses[responseIndex].errorMessage = nil
            activeResponseID = session.promptNodes[nodeIndex].responses[responseIndex].id
            return
        }

        session.promptNodes[nodeIndex].responses[responseIndex].status = .loading
        let providerName = ProviderRegistry.provider(id: event.provider)?.displayName ?? event.provider.capitalized
        switch event.kind {
        case "tab_opened":
            session.promptNodes[nodeIndex].responses[responseIndex].errorMessage = "Opening \(providerName)..."
        case "popup_dismissed":
            session.promptNodes[nodeIndex].responses[responseIndex].errorMessage = "Cleared a page pop-up..."
        case "prompt_injected":
            session.promptNodes[nodeIndex].responses[responseIndex].errorMessage = "Prompt ready..."
        case "prompt_sent":
            session.promptNodes[nodeIndex].responses[responseIndex].errorMessage = "Prompt sent — waiting for response..."
        case "response_detected":
            session.promptNodes[nodeIndex].responses[responseIndex].errorMessage = "Response started..."
        case "waiting_for_completion":
            session.promptNodes[nodeIndex].responses[responseIndex].errorMessage = "Waiting for the final answer..."
        case "completion_confirmed":
            session.promptNodes[nodeIndex].responses[responseIndex].errorMessage = "Final answer detected..."
        case "capturing_response":
            session.promptNodes[nodeIndex].responses[responseIndex].errorMessage = "Copying the final answer..."
        default:
            session.promptNodes[nodeIndex].responses[responseIndex].errorMessage = "Working..."
        }
        activeResponseID = session.promptNodes[nodeIndex].responses[responseIndex].id
    }
}

private struct MarkdownResponseText: View {
    let text: String
    let isActive: Bool
    let isSelected: Bool

    private var blocks: [String] {
        text
            .components(separatedBy: "\n\n")
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: isActive ? 12 : 8) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                blockView(block)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder
    private func blockView(_ block: String) -> some View {
        if isTable(block) {
            Text(block)
                .font(Typography.responseMono())
                .foregroundStyle(textColor.opacity(isActive ? 0.9 : 0.72))
                .lineSpacing(4)
                .fixedSize(horizontal: false, vertical: true)
        } else if block.hasPrefix("#") {
            Text(markdownText(block))
                .font(Typography.responseHeading())
                .foregroundStyle(textColor)
                .padding(.bottom, 2)
                .fixedSize(horizontal: false, vertical: true)
        } else {
            Text(markdownText(block))
                .font(Typography.responseBody())
                .foregroundStyle(textColor)
                .lineSpacing(isActive ? 6 : 4)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var textColor: Color {
        isSelected ? Colours.primaryText : Colours.mutedText
    }

    private func markdownText(_ raw: String) -> AttributedString {
        let options = AttributedString.MarkdownParsingOptions(
            interpretedSyntax: .inlineOnlyPreservingWhitespace
        )
        return (try? AttributedString(markdown: raw, options: options)) ?? AttributedString(raw)
    }

    private func isTable(_ raw: String) -> Bool {
        let lines = raw.split(whereSeparator: \.isNewline)
        guard lines.count >= 2 else { return false }
        return lines.contains { line in
            line.contains("|") && line.contains("---")
        }
    }
}

private struct ChipView: View {
    let title: String
    let onRemove: () -> Void

    var body: some View {
        HStack(spacing: 4) {
            Text(title)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(Colours.primaryText)
            
            Image(systemName: "xmark.circle.fill")
                .foregroundColor(.gray)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 4)
        .background(Color.white.opacity(0.18))
        .cornerRadius(12)
        .contentShape(RoundedRectangle(cornerRadius: 12))
        .onTapGesture(perform: onRemove)
        .pointingCursorOnHover()
    }
}

// Intercepts scroll and magnify events from trackpad/mouse wheel for a natural Figma feel
struct ScrollWheelReader: NSViewRepresentable {
    @Binding var offset: CGSize
    @Binding var zoomScale: CGFloat
    var onZoomAtPoint: ((CGFloat, CGPoint, NSEvent.Phase) -> Void)?
    var onPointerMoved: ((CGPoint) -> Void)?
    
    func makeNSView(context: Context) -> NSView {
        let view = ScrollTrackingView()
        view.onMagnify = { magnification, location, phase in
            onZoomAtPoint?(magnification, location, phase)
        }
        view.onPointerMoved = { point in
            onPointerMoved?(point)
        }
        return view
    }
    
    func updateNSView(_ nsView: NSView, context: Context) {}
}

class ScrollTrackingView: NSView {
    var onMagnify: ((CGFloat, CGPoint, NSEvent.Phase) -> Void)?
    var onPointerMoved: ((CGPoint) -> Void)?
    private var localMonitor: Any?
    
    override var isFlipped: Bool { true }

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        rebuildMonitor()
    }
    
    private func rebuildMonitor() {
        guard localMonitor == nil else { return }

        localMonitor = NSEvent.addLocalMonitorForEvents(matching: [.scrollWheel, .magnify, .mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged]) { [weak self] event in
            guard let self,
                  let window = self.window,
                  event.window === window else {
                return event
            }

            let localPoint = self.convert(event.locationInWindow, from: nil)
            guard self.bounds.contains(localPoint) else {
                return event
            }

            switch event.type {
            case .mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged:
                self.onPointerMoved?(localPoint)
                return event
            case .magnify:
                self.onMagnify?(event.magnification, localPoint, event.phase)
                return nil
            case .scrollWheel:
                return nil
            default:
                return event
            }
        }
    }

    deinit {
        if let localMonitor {
            NSEvent.removeMonitor(localMonitor)
        }
    }
}

class KeyboardTracker: ObservableObject {
    @Published var isSpacePressed = false
    private var localMonitor: Any?

    init() {
        localMonitor = NSEvent.addLocalMonitorForEvents(matching: [.keyDown, .keyUp]) { [weak self] event in
            if event.keyCode == 49 { // Spacebar keycode
                // Do not intercept space if typing in an active text view
                if let window = event.window,
                   let responder = window.firstResponder,
                   responder.isKind(of: NSClassFromString("NSTextView")!) {
                    return event
                }
                DispatchQueue.main.async {
                    self?.isSpacePressed = (event.type == .keyDown)
                }
                return nil // Prevent beeps / inserting spaces
            }
            return event
        }
    }

    deinit {
        if let monitor = localMonitor {
            NSEvent.removeMonitor(monitor)
        }
    }
}

private struct FlowCanvasView: View {
    @EnvironmentObject private var sessionStore: SessionStore
    @Binding var session: CouncilSession
    @Binding var activeResponseID: UUID?
    @Binding var offset: CGSize
    @Binding var zoomScale: CGFloat
    @Binding var promptDraft: String
    let onRemoveProvider: (Provider.ID) -> Void
    let isResizingPanels: Bool
    @AppStorage("automationMode") private var automationModeRaw = AutomationMode.stableVisible.rawValue
    
    @StateObject private var keyboardTracker = KeyboardTracker()
    @State private var dragStartOffset: CGSize = .zero
    @State private var isDraggingGrid = false
    @State private var lastZoomScale: CGFloat = 1.0
    @State private var currentPointerPoint: CGPoint?
    @State private var zoomGestureAnchor: CGPoint = .zero
    @State private var isZoomGestureActive = false

    private let cardSpacing: CGFloat = FlowCardMetrics.width + 24  // 24px gap between model cards
    private let canvasPadding: CGFloat = 40 // visual breathing room on each side
    private let lineCanvasOverscan: CGFloat = 1400

    private var shouldShowUpcomingStage: Bool {
        guard let lastNode = session.promptNodes.last else { return false }
        return lastNode.responses.contains { response in
            response.status == .success && !response.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        }
    }

    private var upcomingStageIndex: Int {
        session.promptNodes.count
    }

    private func beginPan(_ translation: CGSize) {
        NSCursor.closedHand.set()
        isDraggingGrid = true
        offset = CGSize(
            width: dragStartOffset.width + translation.width,
            height: dragStartOffset.height + translation.height
        )
    }

    private func endPan() {
        dragStartOffset = offset
        isDraggingGrid = false
        if keyboardTracker.isSpacePressed {
            NSCursor.openHand.set()
        } else {
            NSCursor.arrow.set()
        }
    }

    private func contentBounds(in size: CGSize) -> CGRect {
        var rects: [CGRect] = []

        if session.promptNodes.isEmpty {
            rects.append(CGRect(x: size.width / 2 - 110, y: 130 - 30, width: 220, height: 60))

            for index in session.selectedProviders.indices {
                let point = upcomingResponsePosition(index: index, count: session.selectedProviders.count, size: size)
                rects.append(CGRect(x: point.x - FlowCardMetrics.width / 2, y: point.y - FlowCardMetrics.height / 2, width: FlowCardMetrics.width, height: FlowCardMetrics.height))
            }

            if session.selectedProviders.count < ProviderRegistry.all.count {
                let point = addUpcomingProviderPosition(count: session.selectedProviders.count, size: size)
                rects.append(CGRect(x: point.x - FlowCardMetrics.width / 2, y: point.y - FlowCardMetrics.height / 2, width: FlowCardMetrics.width, height: FlowCardMetrics.height))
            }
        } else {
            for nodeIdx in session.promptNodes.indices {
                let promptPoint = promptPosition(nodeIdx: nodeIdx, size: size)
                rects.append(CGRect(x: promptPoint.x - 110, y: promptPoint.y - 30, width: 220, height: 60))

                let responses = session.promptNodes[nodeIdx].responses
                for resIdx in responses.indices {
                    let point = responsePosition(nodeIdx: nodeIdx, resIdx: resIdx, count: responses.count, size: size)
                    rects.append(CGRect(x: point.x - FlowCardMetrics.width / 2, y: point.y - FlowCardMetrics.height / 2, width: FlowCardMetrics.width, height: FlowCardMetrics.height))
                }
            }

            if shouldShowUpcomingStage {
                let promptPoint = promptPosition(nodeIdx: upcomingStageIndex, size: size)
                rects.append(CGRect(x: promptPoint.x - 110, y: promptPoint.y - 30, width: 220, height: 60))

                for index in session.selectedProviders.indices {
                    let point = stagedUpcomingResponsePosition(stageIndex: upcomingStageIndex, providerIndex: index, count: session.selectedProviders.count, size: size)
                    rects.append(CGRect(x: point.x - FlowCardMetrics.width / 2, y: point.y - FlowCardMetrics.height / 2, width: FlowCardMetrics.width, height: FlowCardMetrics.height))
                }

                if session.selectedProviders.count < ProviderRegistry.all.count {
                    let point = stagedAddUpcomingProviderPosition(stageIndex: upcomingStageIndex, count: session.selectedProviders.count, size: size)
                    rects.append(CGRect(x: point.x - FlowCardMetrics.width / 2, y: point.y - FlowCardMetrics.height / 2, width: FlowCardMetrics.width, height: FlowCardMetrics.height))
                }
            }
        }

        let union = rects.reduce(into: CGRect.null) { partial, rect in
            partial = partial.union(rect)
        }

        return union.isNull ? CGRect(x: size.width / 2 - 110, y: 100, width: 220, height: 60) : union
    }

    private func frameViewport(in size: CGSize) {
        let bounds = contentBounds(in: size)
        let topPadding: CGFloat = 32
        let sidePadding: CGFloat = canvasPadding
        let bottomPadding: CGFloat = 32
        let availableWidth = max(1, size.width - sidePadding * 2)
        let availableHeight = max(1, size.height - topPadding - bottomPadding)
        let scaleX = availableWidth / max(1, bounds.width)
        let scaleY = availableHeight / max(1, bounds.height)
        let fittedScale = min(1.0, max(0.2, min(scaleX, scaleY)))

        zoomScale = fittedScale
        lastZoomScale = fittedScale
        offset = CGSize(
            width: (size.width - bounds.width * fittedScale) / 2 - bounds.minX * fittedScale,
            height: topPadding - bounds.minY * fittedScale
        )
        dragStartOffset = offset
    }

    private func applyZoom(at point: CGPoint, magnificationDelta: CGFloat) {
        let result = CanvasZoomMath.transformedViewport(
            scale: zoomScale,
            offset: offset,
            anchor: point,
            magnificationDelta: magnificationDelta
        )
        zoomScale = result.scale
        lastZoomScale = result.scale
        offset = result.offset
    }

    private func currentZoomAnchor(in size: CGSize) -> CGPoint {
        currentPointerPoint ?? CGPoint(x: size.width / 2, y: size.height / 2)
    }

    private func beginZoomGesture(at point: CGPoint) {
        zoomGestureAnchor = point
        isZoomGestureActive = true
    }

    private func handleMagnification(_ magnification: CGFloat, at point: CGPoint, phase: NSEvent.Phase) {
        switch phase {
        case .began, .mayBegin:
            beginZoomGesture(at: point)
        case .changed:
            if !isZoomGestureActive {
                beginZoomGesture(at: point)
            }
            updateZoomGesture(magnification: magnification)
        case .ended, .cancelled:
            zoomEndedIfNeeded(phase)
        default:
            break
        }
    }

    private func updateZoomGesture(magnification: CGFloat) {
        let result = CanvasZoomMath.transformedViewport(
            scale: zoomScale,
            offset: offset,
            anchor: zoomGestureAnchor,
            magnificationDelta: magnification
        )
        zoomScale = result.scale
        lastZoomScale = result.scale
        offset = result.offset
    }

    private func zoomEndedIfNeeded(_ phase: NSEvent.Phase) {
        if phase == .ended || phase == .cancelled {
            isZoomGestureActive = false
        }
    }

    private func persistSession() {
        sessionStore.updateSession(session)
    }

    private func toggleSelection(nodeId: UUID, responseId: UUID) {
        guard let nodeIndex = session.promptNodes.firstIndex(where: { $0.id == nodeId }) else { return }
        if session.promptNodes[nodeIndex].selectedResponseIDs.contains(responseId) {
            session.promptNodes[nodeIndex].selectedResponseIDs.removeAll { $0 == responseId }
        } else {
            session.promptNodes[nodeIndex].selectedResponseIDs.append(responseId)
        }
        persistSession()
    }

    private func addUpcomingProvider(_ providerID: String) {
        guard !session.selectedProviders.contains(providerID) else { return }
        session.selectedProviders.append(providerID)
        persistSession()
    }

    var body: some View {
        GeometryReader { geo in
            ZStack {
                // Background gesture-catcher covering the whole canvas panel
                Color.clear
                    .contentShape(Rectangle())
                    .onTapGesture {
                        NSApp.keyWindow?.makeFirstResponder(nil)
                    }
                    .onHover { isHover in
                        if isHover {
                            if keyboardTracker.isSpacePressed {
                                NSCursor.openHand.set()
                            }
                        } else {
                            NSCursor.arrow.set()
                        }
                    }

                Colours.background
                    .allowsHitTesting(false)

                // Trackpad/scroll wheel support with magnification support
                ScrollWheelReader(offset: $offset, zoomScale: $zoomScale, onZoomAtPoint: { magnification, point, phase in
                    handleMagnification(magnification, at: point, phase: phase)
                }, onPointerMoved: { point in
                    currentPointerPoint = point
                })
                
                // Render Nodes & SVG Connection Paths (both scaled and panned in sync!)
                ZStack {
                // SVG Connection Paths
                    if isResizingPanels {
                        Canvas { context, size in
                            context.translateBy(x: lineCanvasOverscan, y: lineCanvasOverscan)
                            drawBezierConnections(context: context, size: geo.size, time: 0)
                        }
                        .frame(
                            width: geo.size.width + lineCanvasOverscan * 2,
                            height: geo.size.height + lineCanvasOverscan * 2
                        )
                        .offset(x: -lineCanvasOverscan, y: -lineCanvasOverscan)
                        .allowsHitTesting(false)
                    } else {
                        TimelineView(.animation) { timeline in
                            Canvas { context, size in
                                context.translateBy(x: lineCanvasOverscan, y: lineCanvasOverscan)
                                drawBezierConnections(context: context, size: geo.size, time: timeline.date.timeIntervalSinceReferenceDate)
                            }
                            .frame(
                                width: geo.size.width + lineCanvasOverscan * 2,
                                height: geo.size.height + lineCanvasOverscan * 2
                            )
                            .offset(x: -lineCanvasOverscan, y: -lineCanvasOverscan)
                            .allowsHitTesting(false)
                        }
                    }
                    
                    ForEach(0..<session.promptNodes.count, id: \.self) { nodeIdx in
                        let node = session.promptNodes[nodeIdx]
                        let pPos = promptPosition(nodeIdx: nodeIdx, size: geo.size)
                        
                        PromptCardView(nodeIdx: nodeIdx, node: node)
                            .position(pPos)
                        
                        ForEach(0..<node.responses.count, id: \.self) { resIdx in
                            let res = node.responses[resIdx]
                            let rPos = responsePosition(nodeIdx: nodeIdx, resIdx: resIdx, count: node.responses.count, size: geo.size)
                            
                            ResponseCardView(
                                nodeIdx: nodeIdx,
                                resIdx: resIdx,
                                res: res,
                                isSelected: node.selectedResponseIDs.contains(res.id),
                                activeResponseID: $activeResponseID,
                                onToggleSelection: {
                                    toggleSelection(nodeId: node.id, responseId: res.id)
                                },
                                onRetry: {
                                    triggerAutomation(nodeId: node.id, responseId: res.id)
                                }
                            )
                            .position(rPos)
                        }
                    }

                    if session.promptNodes.isEmpty {
                        PromptDraftCardView(
                            stepNumber: 1,
                            title: "First Prompt",
                            text: promptDraft
                        )
                            .position(CGPoint(x: geo.size.width / 2, y: 130))

                        ForEach(Array(session.selectedProviders.enumerated()), id: \.element) { index, providerID in
                            UpcomingResponseCardView(
                                label: "1\(indexLetter(index))",
                                providerName: ProviderRegistry.provider(id: providerID)?.displayName ?? providerID,
                                onRemove: {
                                    onRemoveProvider(providerID)
                                }
                            )
                            .position(upcomingResponsePosition(index: index, count: session.selectedProviders.count, size: geo.size))
                        }

                        if session.selectedProviders.count < ProviderRegistry.all.count {
                            AddUpcomingProviderCardView(
                                availableProviders: ProviderRegistry.all.filter { !session.selectedProviders.contains($0.id) },
                                onAdd: addUpcomingProvider
                            )
                            .position(addUpcomingProviderPosition(count: session.selectedProviders.count, size: geo.size))
                        }
                    } else if shouldShowUpcomingStage {
                        PromptDraftCardView(
                            stepNumber: upcomingStageIndex + 1,
                            title: upcomingStageIndex == 0 ? "First Prompt" : "Follow-up Prompt",
                            text: promptDraft
                        )
                        .position(promptPosition(nodeIdx: upcomingStageIndex, size: geo.size))

                        ForEach(Array(session.selectedProviders.enumerated()), id: \.element) { index, providerID in
                            UpcomingResponseCardView(
                                label: "\(upcomingStageIndex + 1)\(indexLetter(index))",
                                providerName: ProviderRegistry.provider(id: providerID)?.displayName ?? providerID,
                                onRemove: {
                                    onRemoveProvider(providerID)
                                }
                            )
                            .position(stagedUpcomingResponsePosition(stageIndex: upcomingStageIndex, providerIndex: index, count: session.selectedProviders.count, size: geo.size))
                        }

                        if session.selectedProviders.count < ProviderRegistry.all.count {
                            AddUpcomingProviderCardView(
                                availableProviders: ProviderRegistry.all.filter { !session.selectedProviders.contains($0.id) },
                                onAdd: addUpcomingProvider
                            )
                            .position(stagedAddUpcomingProviderPosition(stageIndex: upcomingStageIndex, count: session.selectedProviders.count, size: geo.size))
                        }
                    }
                }
                .frame(width: geo.size.width, height: geo.size.height, alignment: .topLeading)
                .scaleEffect(zoomScale, anchor: .topLeading)
                .offset(x: offset.width, y: offset.height)
                
                // Spacebar dragging overlay (captures drags globally when space is held, exactly like Figma)
                if keyboardTracker.isSpacePressed {
                    Color.clear
                        .contentShape(Rectangle())
                        .highPriorityGesture(
                            DragGesture(minimumDistance: 0)
                                .onChanged { value in
                                    beginPan(value.translation)
                                }
                                .onEnded { _ in
                                    endPan()
                                }
                        )
                        .onAppear {
                            NSCursor.openHand.set()
                        }
                        .onDisappear {
                            NSCursor.arrow.set()
                        }
                }
            }
            .contentShape(Rectangle())
            .overlay(alignment: .topLeading) {
                ZStack {
                    Button("") {
                        applyZoom(at: currentZoomAnchor(in: geo.size), magnificationDelta: 0.1)
                    }
                    .keyboardShortcut("+", modifiers: .command)
                    .keyboardShortcut("=", modifiers: .command)

                    Button("") {
                        applyZoom(at: currentZoomAnchor(in: geo.size), magnificationDelta: -0.1)
                    }
                    .keyboardShortcut("-", modifiers: .command)

                    Button("") {
                        frameViewport(in: geo.size)
                    }
                    .keyboardShortcut("0", modifiers: .command)
                }
                .frame(width: 0, height: 0)
                .opacity(0)
            }
            .highPriorityGesture(
                DragGesture(minimumDistance: 1)
                    .onChanged { value in
                        beginPan(value.translation)
                    }
                    .onEnded { _ in
                        endPan()
                    }
            )
            .onAppear {
                frameViewport(in: geo.size)
            }
            .onChange(of: session.id) { _ in
                frameViewport(in: geo.size)
            }
        }
    }
     private func triggerAutomation(nodeId: UUID, responseId: UUID) {
        guard let nIdx = session.promptNodes.firstIndex(where: { $0.id == nodeId }),
              let rIdx = session.promptNodes[nIdx].responses.firstIndex(where: { $0.id == responseId }) else {
            return
        }
        let node = session.promptNodes[nIdx]
        
        session.promptNodes[nIdx].responses[rIdx].status = .loading
        session.promptNodes[nIdx].responses[rIdx].errorMessage = nil
        
        Task {
            let finalPrompt = PromptComposer.composePrompt(for: node, in: session)
            let targetProvider = node.responses[rIdx].providerID
            let command = AutomationCommand(
                command: .continuePromptSession,
                provider: targetProvider,
                prompt: finalPrompt,
                requiresApproval: false,
                providers: [targetProvider],
                sessionId: UUID().uuidString,
                promptNodeId: nodeId.uuidString,
                browserMode: AutomationBrowserMode.selected
            )
            let sessionResult = await AutomationBridge().sendSession(command)
            
            await MainActor.run {
                guard let currentNIdx = session.promptNodes.firstIndex(where: { $0.id == nodeId }) else {
                    return
                }
                
                for idx in 0..<session.promptNodes[currentNIdx].responses.count {
                    let res = session.promptNodes[currentNIdx].responses[idx]
                    let providerID = res.providerID
                    
                    if let providerRes = sessionResult.providers[providerID] {
                        let isSuccess = providerRes.ok && (providerRes.text?.isEmpty == false) && (providerRes.newTurnVerified == true)
                        
                        if isSuccess, let text = providerRes.text {
                            session.promptNodes[currentNIdx].responses[idx].text = text
                            session.promptNodes[currentNIdx].responses[idx].status = .success
                            session.promptNodes[currentNIdx].responses[idx].capturedAt = Date()
                            session.promptNodes[currentNIdx].responses[idx].captureMethod = .nativeCopyButton
                            if res.id == responseId {
                                activeResponseID = responseId
                            }
                        } else if providerRes.status == "login_required" || providerRes.reason == "login_required" {
                            session.promptNodes[currentNIdx].responses[idx].status = .error
                            session.promptNodes[currentNIdx].responses[idx].errorMessage = "Login Required: Please log in to \(providerID.capitalized) in the browser window, then click Retry."
                        } else if providerRes.status == "error" || providerRes.status == "failed" || providerRes.ok == false {
                            if session.promptNodes[currentNIdx].responses[idx].status == .loading || session.promptNodes[currentNIdx].responses[idx].status == .error {
                                session.promptNodes[currentNIdx].responses[idx].status = .error
                                let errorMsg: String
                                if providerRes.newTurnVerified == false {
                                    errorMsg = "Stale response detected - captured text existed before prompt was sent"
                                } else if providerRes.promptEchoVerified == false {
                                    errorMsg = "Prompt echo not verified - prompt may not have been submitted"
                                } else {
                                    errorMsg = providerRes.error ?? providerRes.reason ?? "Automation failed"
                                }
                                session.promptNodes[currentNIdx].responses[idx].errorMessage = errorMsg
                            }
                        }
                    }
                }
            }
        }
    }
    
    private func indexLetter(_ index: Int) -> String {
        let letters = ["a", "b", "c", "d", "e", "f", "g", "h"]
        return index < letters.count ? letters[index] : "\(index)"
    }

    // Position helpers - padded to start 130px from top (increased spacing to 330px between prompt and models, 600px level intervals)
    private func promptPosition(nodeIdx: Int, size: CGSize) -> CGPoint {
        let x = size.width / 2
        let y = CGFloat(nodeIdx * 600 + 130)
        return CGPoint(x: x, y: y)
    }
    
    private func responsePosition(nodeIdx: Int, resIdx: Int, count: Int, size: CGSize) -> CGPoint {
        let xCenter = size.width / 2
        let widthSpan: CGFloat = CGFloat(count - 1) * cardSpacing
        let leftBoundary = xCenter - (widthSpan / 2)
        let x = leftBoundary + CGFloat(resIdx) * cardSpacing
        let y = CGFloat(nodeIdx * 600 + 460) // Shifted down for 3x spacing (460 - 130 = 330px gap)
        return CGPoint(x: x, y: y)
    }

    private func upcomingResponsePosition(index: Int, count: Int, size: CGSize) -> CGPoint {
        responsePosition(nodeIdx: 0, resIdx: index, count: count, size: size)
    }

    private func addUpcomingProviderPosition(count: Int, size: CGSize) -> CGPoint {
        responsePosition(nodeIdx: 0, resIdx: count, count: max(1, count + 1), size: size)
    }

    private func stagedUpcomingResponsePosition(stageIndex: Int, providerIndex: Int, count: Int, size: CGSize) -> CGPoint {
        responsePosition(nodeIdx: stageIndex, resIdx: providerIndex, count: count, size: size)
    }

    private func stagedAddUpcomingProviderPosition(stageIndex: Int, count: Int, size: CGSize) -> CGPoint {
        responsePosition(nodeIdx: stageIndex, resIdx: count, count: max(1, count + 1), size: size)
    }
    
    private func drawBezierConnections(context: GraphicsContext, size: CGSize, time: TimeInterval) {
        if session.promptNodes.isEmpty {
            let promptPoint = CGPoint(x: size.width / 2, y: 130)
            for index in session.selectedProviders.indices {
                let responsePoint = upcomingResponsePosition(index: index, count: session.selectedProviders.count, size: size)
                var path = Path()
                path.move(to: CGPoint(x: promptPoint.x, y: promptPoint.y + 40))
                let responseTopY = responsePoint.y - (FlowCardMetrics.height / 2) - 10
                path.addCurve(
                    to: CGPoint(x: responsePoint.x, y: responseTopY),
                    control1: CGPoint(x: promptPoint.x, y: promptPoint.y + 200),
                    control2: CGPoint(x: responsePoint.x, y: responseTopY - 90)
                )
                context.stroke(path, with: .color(Color.white.opacity(0.24)), style: StrokeStyle(lineWidth: 1.0))
            }
            return
        }

        for nodeIdx in 0..<session.promptNodes.count {
            let node = session.promptNodes[nodeIdx]
            let pPos = promptPosition(nodeIdx: nodeIdx, size: size)
            
            // Connect Prompt to Child Responses
            for resIdx in 0..<node.responses.count {
                let res = node.responses[resIdx]
                let rPos = responsePosition(nodeIdx: nodeIdx, resIdx: resIdx, count: node.responses.count, size: size)
                
                var path = Path()
                path.move(to: CGPoint(x: pPos.x, y: pPos.y + 40))
                let responseTopY = rPos.y - (FlowCardMetrics.height / 2) - 10
                
                path.addCurve(
                    to: CGPoint(x: rPos.x, y: responseTopY),
                    control1: CGPoint(x: pPos.x, y: pPos.y + 200), // Adjusted control pull distance for 330px height gap
                    control2: CGPoint(x: rPos.x, y: responseTopY - 90)
                )
                
                let isSuccess = res.status == .success
                let isConnecting = res.status == .loading

                // Refactored sleek colors and connections
                let strokeColor: Color
                if isSuccess {
                    strokeColor = Color.green.opacity(0.7)
                } else if res.status == .error {
                    strokeColor = Color.orange.opacity(0.85)
                } else {
                    strokeColor = Color.white.opacity(0.28)
                }
                
                // Animate dash direction downward (negative phase = downward flow)
                let style = StrokeStyle(
                    lineWidth: 1.0,
                    dash: (isSuccess || res.status == .error) ? [] : [3, 4],
                    dashPhase: isConnecting ? -CGFloat(time * 120).truncatingRemainder(dividingBy: 14) : 0
                )
                context.stroke(path, with: .color(strokeColor), style: style)
            }
            
            // Connect previous selected response to next Prompt Node
            if nodeIdx > 0 {
                let prevNode = session.promptNodes[nodeIdx - 1]
                for prevResIdx in 0..<prevNode.responses.count {
                    let prevRes = prevNode.responses[prevResIdx]
                    if node.injectedResponseIDs.contains(prevRes.id),
                       prevRes.status == .success,
                       !prevRes.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        let prevRPos = responsePosition(nodeIdx: nodeIdx - 1, resIdx: prevResIdx, count: prevNode.responses.count, size: size)
                        let previousResponseBottomY = prevRPos.y + (FlowCardMetrics.height / 2) + 10
                        var path = Path()
                        path.move(to: CGPoint(x: prevRPos.x, y: previousResponseBottomY))
                        path.addCurve(
                            to: CGPoint(x: pPos.x, y: pPos.y - 40),
                            control1: CGPoint(x: prevRPos.x, y: previousResponseBottomY + 60),
                            control2: CGPoint(x: pPos.x, y: pPos.y - 90)
                        )
                        context.stroke(path, with: .color(Color.white.opacity(0.4)), style: StrokeStyle(lineWidth: 1.0))
                    }
                }
            }
        }

        if shouldShowUpcomingStage {
            let promptPoint = promptPosition(nodeIdx: upcomingStageIndex, size: size)
            for index in session.selectedProviders.indices {
                let responsePoint = stagedUpcomingResponsePosition(stageIndex: upcomingStageIndex, providerIndex: index, count: session.selectedProviders.count, size: size)
                var path = Path()
                path.move(to: CGPoint(x: promptPoint.x, y: promptPoint.y + 40))
                let responseTopY = responsePoint.y - (FlowCardMetrics.height / 2) - 10
                path.addCurve(
                    to: CGPoint(x: responsePoint.x, y: responseTopY),
                    control1: CGPoint(x: promptPoint.x, y: promptPoint.y + 200),
                    control2: CGPoint(x: responsePoint.x, y: responseTopY - 90)
                )
                context.stroke(
                    path,
                    with: .color(Color.white.opacity(0.24)),
                    style: StrokeStyle(lineWidth: 1.0, dash: [3, 4])
                )
            }
        }
    }
}

private struct PromptCardView: View {
    let nodeIdx: Int
    let node: PromptNode
    @State private var isVisible = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text("\(nodeIdx + 1).")
                    .font(.system(size: 10, weight: .bold))
                    .foregroundStyle(Colours.primaryText)
                    .frame(width: 22, height: 22)
                    .background(Circle().fill(Color.white.opacity(0.12)))
                
                Text(nodeIdx == 0 ? "Initial Prompt" : "Follow-up Prompt")
                    .font(.system(size: 11, weight: .bold))
                    .foregroundStyle(Colours.mutedText)
            }
            Text(node.text.isEmpty ? "Empty Draft" : node.text)
                .font(.system(size: 13))
                .foregroundStyle(Colours.primaryText)
                .lineLimit(2)
        }
        .padding(12)
        .frame(width: 220, alignment: .leading)
        .background(Colours.panel)
        .cornerRadius(8)
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .stroke(Color.white.opacity(0.24), lineWidth: 1.5)
        )
        .opacity(isVisible ? 1 : 0)
        .scaleEffect(isVisible ? 1 : 0.98, anchor: .top)
        .offset(y: isVisible ? 0 : -6)
        .animation(.easeOut(duration: 1.2), value: isVisible)
        .onAppear {
            isVisible = true
        }
    }
}

private struct PromptDraftCardView: View {
    let stepNumber: Int
    let title: String
    let text: String

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text("\(stepNumber).")
                    .font(.system(size: 10, weight: .bold))
                    .foregroundStyle(Colours.primaryText)
                    .frame(width: 22, height: 22)
                    .background(Circle().fill(Color(hex: "#2A2A2A")))

                Text(title)
                    .font(.system(size: 11, weight: .bold))
                    .foregroundStyle(Colours.mutedText)
            }

            let trimmedText = text.trimmingCharacters(in: .whitespacesAndNewlines)
            Text(trimmedText.isEmpty ? "No prompt entered yet" : text)
                .font(.system(size: 13))
                .foregroundStyle(trimmedText.isEmpty ? Colours.mutedText : Colours.primaryText)
                .lineLimit(3)
        }
        .padding(12)
        .frame(width: 220, alignment: .leading)
        .background(Colours.panel)
        .cornerRadius(8)
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .strokeBorder(Color.white.opacity(0.24), style: StrokeStyle(lineWidth: 1.5, dash: [6, 5]))
        )
    }
}

struct CardLoadingSpinner: View {
    @State private var isAnimating = false
    
    var body: some View {
        Circle()
            .trim(from: 0, to: 0.7)
            .stroke(Color.yellow, lineWidth: 1.5)
            .frame(width: 10, height: 10)
            .rotationEffect(Angle(degrees: isAnimating ? 360 : 0))
            .onAppear {
                withAnimation(Animation.linear(duration: 1.0).repeatForever(autoreverses: false)) {
                    isAnimating = true
                }
            }
    }
}

struct PulsingLoaderView: View {
    @State private var opacity = 0.3
    
    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            RoundedRectangle(cornerRadius: 2)
                .fill(Color.white.opacity(0.12))
                .frame(width: 140, height: 6)
            RoundedRectangle(cornerRadius: 2)
                .fill(Color.white.opacity(0.12))
                .frame(width: 110, height: 6)
            RoundedRectangle(cornerRadius: 2)
                .fill(Color.white.opacity(0.12))
                .frame(width: 80, height: 6)
        }
        .opacity(opacity)
        .onAppear {
            withAnimation(Animation.easeInOut(duration: 0.8).repeatForever(autoreverses: true)) {
                opacity = 0.8
            }
        }
    }
}

private enum FlowCardMetrics {
    static let width: CGFloat = 196
    static let height: CGFloat = 112
}

private struct UpcomingResponseCardView: View {
    let label: String
    let providerName: String
    let onRemove: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("\(label).")
                        .font(.system(size: 9, weight: .bold))
                        .foregroundStyle(Colours.primaryText)
                        .frame(width: 20, height: 20)
                        .background(Circle().fill(Color(hex: "#2A2A2A")))

                    Text(providerName)
                        .font(.system(size: 12, weight: .bold))
                        .foregroundStyle(Colours.primaryText)
                }

                Spacer()

                Image(systemName: "xmark")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(Colours.mutedText)
                    .padding(4)
                    .contentShape(Rectangle())
                    .onTapGesture(perform: onRemove)
            }

            Text("Upcoming")
                .font(.system(size: 11).italic())
                .foregroundStyle(Colours.mutedText)
        }
        .padding(12)
        .frame(width: FlowCardMetrics.width, height: FlowCardMetrics.height, alignment: .leading)
        .background(Colours.panel.opacity(0.92))
        .cornerRadius(8)
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .strokeBorder(Color.white.opacity(0.24), style: StrokeStyle(lineWidth: 1.5, dash: [6, 5]))
        )
    }
}

private struct AddUpcomingProviderCardView: View {
    let availableProviders: [Provider]
    let onAdd: (String) -> Void

    var body: some View {
        Menu {
            Button("All") {
                availableProviders.forEach { onAdd($0.id) }
            }
            ForEach(availableProviders) { provider in
                Button(provider.displayName) {
                    onAdd(provider.id)
                }
            }
        } label: {
            RoundedRectangle(cornerRadius: 8)
                .strokeBorder(Color.white.opacity(0.24), style: StrokeStyle(lineWidth: 1.5, dash: [6, 5]))
                .background(
                    RoundedRectangle(cornerRadius: 8)
                        .fill(Colours.panel.opacity(0.92))
                )
                .frame(width: FlowCardMetrics.width, height: FlowCardMetrics.height)
                .overlay(
                    Image(systemName: "plus")
                        .font(.system(size: 22, weight: .semibold))
                        .foregroundStyle(Colours.primaryText)
                )
        }
        .buttonStyle(.plain)
        .pointingCursorOnHover()
    }
}

private struct ResponseCardView: View {
    let nodeIdx: Int
    let resIdx: Int
    let res: ProviderResponse
    let isSelected: Bool
    @Binding var activeResponseID: UUID?
    let onToggleSelection: () -> Void
    let onRetry: () -> Void

    private var providerName: String {
        ProviderRegistry.provider(id: res.providerID)?.displayName ?? res.providerID
    }

    private var isActive: Bool {
        activeResponseID == res.id
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 4) {
                    // Circle index badge sits above model name
                    Text("\(nodeIdx + 1)\(indexLetter(resIdx))")
                        .font(Typography.responseLabel())
                        .foregroundStyle(res.status == .success ? Color.black : Colours.primaryText)
                        .frame(width: 20, height: 20)
                        .background(Circle().fill(indexBadgeColor))
                    
                    Text(providerName)
                        .font(Typography.responseLabel())
                        .foregroundStyle(Colours.primaryText)
                }
                Spacer()
                Image(systemName: isSelected ? "checkmark.square.fill" : "square")
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(isSelected ? Colours.primaryText : Colours.mutedText)
            }
            cardText(res: res)
        }
        .padding(14)
        .frame(width: FlowCardMetrics.width, height: FlowCardMetrics.height, alignment: .leading)
        .background(res.status == .pending ? Colours.panel.opacity(0.92) : (isActive || isSelected ? Colours.inputBackground : Colours.panel))
        .cornerRadius(8)
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .stroke(isActive || isSelected ? Color.white.opacity(0.75) : Color.white.opacity(0.24), lineWidth: 1.5)
        )
        .contentShape(Rectangle())
        .onTapGesture {
            if activeResponseID == res.id {
                activeResponseID = nil
                DispatchQueue.main.async {
                    activeResponseID = res.id
                }
            } else {
                activeResponseID = res.id
            }
            onToggleSelection()
            NSApp.keyWindow?.makeFirstResponder(nil)
        }
        .pointingCursorOnHover()
        .opacity(1)
        .animation(.easeOut(duration: 0.2), value: isSelected)
        .animation(.easeOut(duration: 0.2), value: isActive)
        .animation(.easeOut(duration: 1.0), value: res.status)
        .contextMenu {
            if res.status == .error {
                Button(action: onRetry) {
                    Label("Retry", systemImage: "arrow.clockwise")
                }
            }
        }
    }
    
    private func indexLetter(_ index: Int) -> String {
        let letters = ["a", "b", "c", "d", "e", "f", "g", "h"]
        return index < letters.count ? letters[index] : "\(index)"
    }
    
    private func cardText(res: ProviderResponse) -> some View {
        if !res.text.isEmpty {
            return AnyView(Text(res.text)
                .font(Typography.responseCompact())
                .foregroundStyle(Colours.mutedText)
                .lineSpacing(4)
                .lineLimit(3))
        } else if res.status == .loading {
            return AnyView(PulsingLoaderView())
        } else if res.status == .error {
            let errorMsg = res.errorMessage ?? "Automation failed"
            return AnyView(Text(errorMsg)
                .font(.system(size: 11).italic())
                .foregroundStyle(Color.orange.opacity(0.85))
                .lineLimit(3))
        } else {
            return AnyView(Text("Pending execution...")
                .font(.system(size: 11).italic())
                .foregroundStyle(Colours.mutedText))
        }
    }

    private var indexBadgeColor: Color {
        switch res.status {
        case .success:
            return Color.green.opacity(0.9)
        case .error:
            return Color.orange.opacity(0.9)
        case .pending, .loading:
            return Color(hex: "#2A2A2A")
        }
    }
}

private struct InfiniteGrid: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path()
        let step: CGFloat = 20 // 20px instead of 40px (more lines)
        
        for x in stride(from: rect.minX, to: rect.maxX, by: step) {
            path.move(to: CGPoint(x: x, y: rect.minY))
            path.addLine(to: CGPoint(x: x, y: rect.maxY))
        }
        for y in stride(from: rect.minY, to: rect.maxY, by: step) {
            path.move(to: CGPoint(x: rect.minX, y: y))
            path.addLine(to: CGPoint(x: rect.maxX, y: y))
        }
        return path
    }
}
