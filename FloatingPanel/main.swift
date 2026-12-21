import AppKit
import SwiftUI

final class HUD: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
    weak var board: Board?
    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        guard let board, event.modifierFlags.intersection(.deviceIndependentFlagsMask) == .command else {
            return super.performKeyEquivalent(with:event)
        }
        switch event.charactersIgnoringModifiers {
        case "w": orderOut(nil)
        case "q": NSApp.terminate(nil)
        case "n": board.edit()
        case "1": board.select(.sessions)
        case "2": board.select(.todos)
        case "k": board.dismiss()
        case "3": board.toggleMail()
        default:
            if let editor = firstResponder as? NSTextView {
                switch event.charactersIgnoringModifiers {
                case "a": editor.selectAll(nil)
                case "v": editor.paste(nil)
                case "c": editor.copy(nil)
                case "x": editor.cut(nil)
                case "z": editor.undoManager?.undo()
                default: return super.performKeyEquivalent(with:event)
                }
            } else { return super.performKeyEquivalent(with:event) }
        }
        return true
    }
    override func cancelOperation(_ sender:Any?) {
        if board?.draft != nil || board?.deleteTarget != nil { board?.cancel() }
        else { board?.dismiss() }
    }
}

final class FirstClick: NSHostingView<BoardView> {
    override func acceptsFirstMouse(for event:NSEvent?) -> Bool { true }
}

@MainActor
final class PanelApp: NSObject, NSApplicationDelegate {
    let panel = HUD(contentRect:NSRect(x:0,y:0,width:214,height:38),styleMask:[.borderless,.nonactivatingPanel],
                    backing:.buffered,defer:false)
    let board = Board()
    lazy var bridge = SharedIsland(self)
    private let glass = NSGlassEffectView()
    private var visibilityObserver: Any?
    let item = NSStatusBar.system.statusItem(withLength:NSStatusItem.squareLength)
    private var anchor = NSPoint.zero
    private var dragging = false
    private var blocked = false
    private var lastInside: Bool?
    private var changedAt = ProcessInfo.processInfo.systemUptime
    private var hoverTimer: Timer?
    private var lastMode: Mode = .compact
    private var allowHover = !UserDefaults.standard.bool(forKey:"clickOnly")
    private let hoverItem = NSMenuItem(title:"悬停自动展开",action:#selector(changeHover),keyEquivalent:"")
    private var screen: NSScreen {
        NSScreen.screens.first { $0.frame.contains(anchor) } ?? NSScreen.screens[0]
    }
    func applicationDidFinishLaunching(_ notification:Notification) {
        let menu = NSMenu()
        for (title, action) in [("显示 / 隐藏",#selector(toggle)),("固定展开",#selector(pin)),("收成灵动岛",#selector(fold)),
                                ("移回屏幕顶部",#selector(reset)),("添加任务…",#selector(add)),
                                ("打开网页版",#selector(browser)),("退出 Clawd Float",#selector(quit))] {
            if action == #selector(reset) {
                hoverItem.target = self
                hoverItem.state = allowHover ? .on : .off
                menu.addItem(hoverItem)
            }
            if action == #selector(add) || action == #selector(quit) { menu.addItem(.separator()) }
            menu.addItem(withTitle:title,action:action,keyEquivalent:"").target = self
        }
        item.button?.image = NSImage(systemSymbolName:"rectangle.on.rectangle",accessibilityDescription:"Clawd Studio")
        item.button?.toolTip = "Clawd Studio"
        item.menu = menu
        panel.title = "Clawd Float"
        panel.board = board
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces,.fullScreenAuxiliary,.ignoresCycle]
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.isReleasedWhenClosed = false
        panel.acceptsMouseMovedEvents = true
        let root = FirstClick(rootView:BoardView(board:board))
        root.sizingOptions = []
        root.wantsLayer = true
        glass.style = .regular
        glass.cornerRadius = 19
        #if compiler(>=6.4)
        if #available(macOS 27.0, *) { glass.effectIsInteractive = true }
        #endif
        glass.contentView = root
        panel.contentView = glass
        board.toggleMail = { [weak self] in self?.bridge.toggleMail() }
        board.openingClawd = { [weak self] in self?.bridge.yieldMailIfNeeded() }
        visibilityObserver = NotificationCenter.default.addObserver(forName:NSWindow.didChangeOcclusionStateNotification,object:panel,queue:.main) { [weak self] _ in
            MainActor.assumeIsolated { self?.bridge.publish() }
        }
        board.layout = { [weak self] in self?.layout() }
        #if !TEST
        board.showEditor = { [weak self] in self?.panel.makeKeyAndOrderFront(nil) }
        #endif
        board.dismiss = { [weak self] in self?.fold() }
        board.reposition = { [weak self] in self?.reset() }
        board.drag = { [weak self] event in self?.drag(event) }
        anchor = defaultAnchor()
        #if TEST
        layout()
        panel.alphaValue = 0
        runChecks()
        #else
        if let point = UserDefaults.standard.string(forKey:"islandAnchor") {
            let saved = NSPointFromString(point)
            if NSScreen.screens.contains(where:{ $0.frame.contains(saved) }) { anchor = saved }
        }
        layout()
        panel.orderFrontRegardless()
        bridge.start()
        hoverTimer = Timer.scheduledTimer(withTimeInterval:0.09,repeats:true) { [weak self] _ in
            MainActor.assumeIsolated { self?.track(NSEvent.mouseLocation, now:ProcessInfo.processInfo.systemUptime) }
        }
        Task {
            while !Task.isCancelled {
                await board.tick()
                await board.refresh()
                try? await Task.sleep(for:.seconds(panel.isVisible || board.focus != nil ? 1 : 5))
            }
        }
        #endif
    }

    private func defaultAnchor() -> NSPoint {
        let b = NSScreen.screens[0].visibleFrame
        return NSPoint(x:b.midX,y:b.maxY-7)
    }

    func layout() {
        guard !dragging else { return }
        let b = screen.visibleFrame.insetBy(dx:6,dy:6)
        let limit = min(630, b.height)
        if limit != board.maxHeight { board.maxHeight = limit }
        let size = board.size
        glass.cornerRadius = board.mode == .compact ? min(25,size.height / 2) : 26
        let x = max(b.minX,min(anchor.x - size.width/2,b.maxX - size.width))
        let y = max(b.minY,min(anchor.y,b.maxY) - size.height)
        let frame = NSRect(origin:NSPoint(x:x.rounded(),y:y.rounded()),size:size)
        if panel.frame != frame {
            panel.setFrame(frame,display:true)
            panel.invalidateShadow()
        }
        if (board.mode == .compact) != (lastMode == .compact) && panel.isVisible &&
            !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
            let effect = CABasicAnimation(keyPath:"opacity")
            effect.fromValue = 0.48
            effect.toValue = 1
            effect.duration = 0.16
            panel.contentView?.layer?.add(effect,forKey:"reveal")
            if board.mode != .compact {
                let reveal = CABasicAnimation(keyPath:"transform")
                let origin = CATransform3DMakeTranslation(size.width * 0.055, panel.contentView?.isFlipped == true ? 0 : size.height * 0.11, 0)
                reveal.fromValue = CATransform3DScale(origin,0.89,0.89,1)
                reveal.toValue = CATransform3DIdentity
                reveal.duration = 0.19
                reveal.timingFunction = CAMediaTimingFunction(name:.easeOut)
                panel.contentView?.layer?.add(reveal,forKey:"expand")
            }
        }
        lastMode = board.mode
        bridge.publish()
    }
    private func drag(_ event:NSEvent) {
        dragging = true
        panel.performDrag(with:event)
        dragging = false
        let b = (panel.screen ?? screen).visibleFrame.insetBy(dx:7,dy:7)
        let f = panel.frame
        var x = f.midX
        var y = f.maxY
        if abs(x - b.midX) < 32 { x = b.midX }
        if f.minX < b.minX + 20 { x = b.minX + 1 }
        if f.maxX > b.maxX - 20 { x = b.maxX - 1 }
        if y > b.maxY - 26 { y = b.maxY }
        if f.minY < b.minY + 20 { y = b.minY + 38 }
        anchor = NSPoint(x:min(b.maxX,max(x,b.minX)),y:min(b.maxY,max(y,b.minY)))
        UserDefaults.standard.set(NSStringFromPoint(anchor),forKey:"islandAnchor")
        if board.mode != .compact { board.setMode(.pinned) }
        layout()
    }
    func track(_ point:NSPoint, now:TimeInterval) {
        guard panel.isVisible, !dragging, allowHover else { return }
        let inside = panel.frame.insetBy(dx:-2,dy:-2).contains(point)
        if lastInside != inside {
            lastInside = inside
            changedAt = now
        }
        if !inside { blocked = false }
        guard !blocked, NSEvent.pressedMouseButtons == 0 else { return }
        if board.mode == .compact && board.mail != nil &&
            (point.x > panel.frame.maxX - 70 || board.mail?.expanded == true) {
            changedAt = now
            return
        }
        if inside && board.mode == .compact && now - changedAt >= 0.18 {
            board.setMode(.peek)
        } else if !inside && board.mode == .peek && now - changedAt >= 0.55 &&
                    board.draft == nil && board.deleteTarget == nil && !board.saving {
            board.setMode(.compact)
        }
    }
    func applicationWillTerminate(_ notification:Notification) {
        if let visibilityObserver { NotificationCenter.default.removeObserver(visibilityObserver) }
        bridge.stop()
    }
    func applicationDidChangeScreenParameters(_ notification:Notification) {
        if !NSScreen.screens.contains(where:{ $0.frame.contains(anchor) }) { anchor = defaultAnchor() }
        layout()
    }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool) -> Bool {
        pin()
        return true
    }
    @objc func changeHover() {
        allowHover.toggle()
        hoverItem.state = allowHover ? .on : .off
        UserDefaults.standard.set(!allowHover,forKey:"clickOnly")
        if !allowHover && board.mode == .peek { pin() }
    }
    @objc func fold() {
        blocked = true
        board.setMode(.compact)
        panel.resignKey()
    }
    @objc func pin() { board.setMode(.pinned); panel.orderFrontRegardless() }
    @objc func reset() {
        anchor = defaultAnchor()
        UserDefaults.standard.removeObject(forKey:"islandAnchor")
        layout()
        panel.orderFrontRegardless()
    }
    @objc func toggle() {
        if panel.isVisible { panel.orderOut(nil) } else { panel.orderFrontRegardless() }
        bridge.publish()
    }
    @objc func add() { pin(); board.edit() }
    @objc func browser() { NSWorkspace.shared.open(Service.base) }
    @objc func quit() { NSApp.terminate(nil) }
}

let app = NSApplication.shared
let delegate = MainActor.assumeIsolated { PanelApp() }
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
