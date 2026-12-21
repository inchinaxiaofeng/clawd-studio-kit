import Cocoa
import WebKit

let home = URL(string: "http://127.0.0.1:23338/")!
let width: CGFloat = 356

final class HUD: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        if event.modifierFlags.intersection(.deviceIndependentFlagsMask) == .command {
            switch event.charactersIgnoringModifiers {
            case "w": orderOut(nil); return true
            case "q": NSApp.terminate(nil); return true
            default: break
            }
        }
        return super.performKeyEquivalent(with: event)
    }
}

final class Grip: NSView {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func resetCursorRects() { addCursorRect(bounds, cursor: .openHand) }
    override func mouseDown(with event: NSEvent) {
        NSCursor.closedHand.push()
        window?.performDrag(with: event)
        NSCursor.pop()
    }
}

final class PanelApp: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    let panel = HUD(contentRect: NSRect(x: 0, y: 0, width: width, height: 96),
                    styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
    let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    var web: WKWebView!
    let grip = Grip()
    var requested: CGFloat = 96
    var retry: Timer?
    let offline = NSTextField(wrappingLabelWithString: "正在连接 Clawd Studio…")

    func applicationDidFinishLaunching(_ notification: Notification) {
        let menu = NSMenu()
        for (name, action) in [("显示 / 隐藏悬浮窗", #selector(toggle)), ("移回主屏右上角", #selector(reset)),
                               ("打开网页版", #selector(browser)), ("退出悬浮窗", #selector(quit))] {
            menu.addItem(withTitle: name, action: action, keyEquivalent: "").target = self
        }
        item.button?.image = NSImage(systemSymbolName: "rectangle.on.rectangle", accessibilityDescription: "Clawd Studio")
        item.button?.toolTip = "Clawd Studio"
        item.menu = menu
        panel.title = "Clawd Studio"
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.delegate = self
        let root = panel.contentView!
        root.wantsLayer = true
        root.layer?.cornerRadius = 16
        root.layer?.masksToBounds = true
        root.layer?.backgroundColor = NSColor(red: 0.985, green: 0.974, blue: 0.95, alpha: 1).cgColor
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        let script = try! String(contentsOf: Bundle.main.url(forResource: "panel", withExtension: "js")!, encoding: .utf8)
        config.userContentController.add(self, name: "panel")
        config.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentEnd, forMainFrameOnly: true))
        web = WKWebView(frame: root.bounds, configuration: config)
        web.autoresizingMask = [.width, .height]
        web.navigationDelegate = self
        web.isHidden = true
        root.addSubview(web)
        offline.frame = root.bounds.insetBy(dx: 16, dy: 18)
        offline.autoresizingMask = [.width, .height]
        offline.textColor = .darkGray
        offline.alignment = .center
        root.addSubview(offline)
        grip.frame = NSRect(x: 0, y: root.bounds.height - 48, width: 166, height: 48)
        grip.autoresizingMask = [.minYMargin]
        grip.toolTip = "按住拖动悬浮窗"
        root.addSubview(grip)
        restore()
        #if TEST
        runChecks()
        web.loadHTMLString(try! String(contentsOfFile: CommandLine.arguments[1], encoding: .utf8), baseURL: home)
        #else
        panel.orderFrontRegardless()
        load()
        #endif
    }

    func load() {
        retry?.invalidate()
        web.load(URLRequest(url: home, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 5))
    }
    func disconnected() {
        offline.stringValue = "本机面板服务未连接，正在重试…\n若服务已关闭，请在终端运行 agy-start"
        offline.isHidden = false
        web.isHidden = true
        resize(96)
        retry?.invalidate()
        retry = Timer.scheduledTimer(withTimeInterval: 5, repeats: false) { [weak self] _ in
            Task { @MainActor in self?.load() }
        }
    }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { disconnected() }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { disconnected() }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { load() }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(action.request.url == home && action.targetFrame?.isMainFrame == true ? .allow : .cancel)
    }

    func userContentController(_ controller: WKUserContentController, didReceive msg: WKScriptMessage) {
        guard msg.frameInfo.isMainFrame, msg.frameInfo.request.url == home else { return }
        if let height = msg.body as? CGFloat, height.isFinite {
            offline.isHidden = true
            web.isHidden = false
            resize(min(680, max(52, ceil(height))))
        } else if let action = msg.body as? String {
            switch action {
            case "report": openReport()
            case "hide": panel.orderOut(nil)
            default: break
            }
        }
    }

    func openReport() {
        let base = FileManager.default.homeDirectoryForCurrentUser
        let config = base.appendingPathComponent(".config/clawd-studio/config.json")
        struct Settings: Decodable { let daily_dir: String? }
        let settings = try? JSONDecoder().decode(Settings.self, from: Data(contentsOf: config))
        let path = (settings?.daily_dir ?? "~/clawd-daily") as NSString
        let dir = URL(fileURLWithPath: path.expandingTildeInPath)
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.dateFormat = "yyyy-MM-dd"
        let file = dir.appendingPathComponent(format.string(from: Date()) + ".html")
        if FileManager.default.fileExists(atPath: file.path) {
            NSWorkspace.shared.open(file)
        } else {
            web.evaluateJavaScript("window.noReport()")
        }
    }

    func restore() {
        if let point = UserDefaults.standard.string(forKey: "topLeft") {
            let saved = NSPointFromString(point)
            if let screen = NSScreen.screens.first(where: { $0.frame.contains(saved) }) {
                place(saved, on: screen)
                return
            }
        }
        positionDefault()
    }
    func positionDefault() {
        guard let screen = NSScreen.screens.first else { return }
        let frame = screen.visibleFrame
        place(NSPoint(x: frame.maxX - width - 18, y: frame.maxY - 18), on: screen)
    }
    func place(_ point: NSPoint, on screen: NSScreen) {
        let bounds = screen.visibleFrame.insetBy(dx: 5, dy: 5)
        let h = min(requested, bounds.height)
        let x = max(bounds.minX, min(point.x, bounds.maxX - width))
        let y = max(bounds.minY, min(point.y, bounds.maxY) - h)
        let frame = NSRect(x: x, y: y, width: width, height: h)
        if panel.frame != frame {
            panel.setFrame(frame, display: true)
            panel.invalidateShadow()
        }
    }
    func resize(_ height: CGFloat) {
        requested = height
        if let screen = panel.screen ?? NSScreen.main {
            place(NSPoint(x: panel.frame.minX, y: panel.frame.maxY), on: screen)
        }
    }
    func windowDidMove(_ note: Notification) {
        #if !TEST
        UserDefaults.standard.set(NSStringFromPoint(NSPoint(x: panel.frame.minX, y: panel.frame.maxY)), forKey: "topLeft")
        #endif
    }
    func applicationDidChangeScreenParameters(_ notification: Notification) { restore() }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        panel.orderFrontRegardless()
        return true
    }
    @objc func reset() { positionDefault(); panel.orderFrontRegardless() }
    @objc func toggle() { if panel.isVisible { panel.orderOut(nil) } else { panel.orderFrontRegardless() } }
    @objc func browser() { NSWorkspace.shared.open(home) }
    @objc func quit() { NSApp.terminate(nil) }
}

let app = NSApplication.shared
let delegate = PanelApp()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
