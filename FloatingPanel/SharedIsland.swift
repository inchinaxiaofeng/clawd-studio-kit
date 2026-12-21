import AppKit

/// The bridge only accepts counters and presentation state. It has no
/// credential, mail content, action URL or arbitrary command channel.
struct MailPresence: Equatable {
    let unread: Int
    let expanded: Bool
    let online: Bool

    init?(_ info: [AnyHashable:Any]) {
        guard let raw = info["unread"] as? NSNumber, CFGetTypeID(raw) != CFBooleanGetTypeID(),
              let count = raw as? Int, (0...Int(Int32.max)).contains(count),
              let expansion = info["expanded"] as? NSNumber, CFGetTypeID(expansion) == CFBooleanGetTypeID(),
              let connection = info["online"] as? NSNumber, CFGetTypeID(connection) == CFBooleanGetTypeID()
        else { return nil }
        self.unread = count
        self.expanded = expansion.boolValue
        self.online = connection.boolValue
    }
}

@MainActor
final class SharedIsland: NSObject {
    static let hostName = Notification.Name("local.clawdstudio.island.host.v1")
    static let mailName = Notification.Name("local.clawdstudio.island.mail.v1")
    static let commandName = Notification.Name("local.clawdstudio.island.command.v1")
    private let center = DistributedNotificationCenter.default()
    private weak var app: PanelApp?
    private var timer: Timer?
    private var started = false
    private var received: TimeInterval?
    private var previousFrame: NSRect?
    private var previousVisible = false
    private var previousExpanded = false
    private var pendingShow: Task<Void,Never>?
    private var suppressUntil: TimeInterval = 0
    private var now: TimeInterval { ProcessInfo.processInfo.systemUptime }

    #if TEST
    var events: [(Notification.Name,[String:Any])] = []
    #endif
    init(_ app: PanelApp) { self.app = app }

    func start() {
        guard !started else { return }
        started = true
        #if !TEST
        center.addObserver(self,selector:#selector(arrived(_:)),name:Self.mailName,object:nil,suspensionBehavior:.deliverImmediately)
        let heartbeat = Timer(timeInterval:2,repeats:true) { [weak self] _ in
            MainActor.assumeIsolated { self?.pulse() }
        }
        timer = heartbeat
        RunLoop.main.add(heartbeat,forMode:.common)
        #endif
        publish(force:true)
    }
    func stop() {
        pendingShow?.cancel()
        timer?.invalidate()
        center.removeObserver(self)
        publish(force:true,exiting:true)
        started = false
    }
    private func send(_ name:Notification.Name, _ info:[String:Any]) {
        #if TEST
        events.append((name,info))
        #else
        center.postNotificationName(name,object:nil,userInfo:info,deliverImmediately:true)
        #endif
    }
    func publish(force:Bool = false,exiting:Bool = false) {
        guard started, let app else { return }
        let frame = app.panel.frame
        let visible = app.panel.isVisible && !exiting
        let expanded = app.board.mode != .compact
        guard force || frame != previousFrame || visible != previousVisible || expanded != previousExpanded else { return }
        previousFrame = frame
        previousVisible = visible
        previousExpanded = expanded
        send(Self.hostName,["visible":visible,"expanded":expanded,"frame":NSStringFromRect(frame)])
    }
    private func pulse() {
        expire(at:now)
        publish(force:true)
    }
    func expire(at time:TimeInterval) {
        guard let received, time - received > 6, let app else { return }
        self.received = nil
        app.board.mail = nil
        app.layout()
    }
    @objc private func arrived(_ note:Notification) {
        guard let info = note.userInfo else { return }
        receive(info,at:now)
    }
    func receive(_ info:[AnyHashable:Any], at time:TimeInterval) {
        guard let app, let next = MailPresence(info) else { return }
        if next.expanded { pendingShow?.cancel(); pendingShow = nil }
        received = time
        let prior = app.board.mail
        guard next != prior else { return }
        app.board.mail = next
        // An explicit request to reveal Clawd takes precedence over a stale
        // heartbeat from the other process while it is closing its window.
        if next.expanded && prior?.expanded != true && app.panel.isVisible &&
           app.board.mode != .compact && time >= suppressUntil {
            app.fold()
        } else {
            app.layout()
        }
        if let prior, prior.online && next.online && next.unread > prior.unread {
            app.board.announce("Agent Mail · 新增 \(next.unread - prior.unread) 封未读")
        }
    }
    func toggleMail() {
        guard let app, let mail = app.board.mail else { return }
        let fromPanel = app.board.mode != .compact
        if fromPanel { app.fold() }
        let show = fromPanel || !mail.expanded
        command(show:show)
        if show {
            pendingShow = Task { [weak self] in
                try? await Task.sleep(for:.seconds(2.5))
                guard !Task.isCancelled, let self, let app = self.app, app.board.mail?.expanded != true else { return }
                self.pendingShow = nil
                if fromPanel && app.panel.isVisible && app.board.mode == .compact { app.board.setMode(.expanded) }
                app.board.feedback("邮箱未响应，请检查 Agent Mail Float")
            }
        }
    }
    func yieldMailIfNeeded() {
        guard app?.board.mail?.expanded == true || pendingShow != nil else { return }
        command(show:false)
    }
    private func command(show:Bool) {
        guard let app else { return }
        pendingShow?.cancel()
        pendingShow = nil
        suppressUntil = show ? 0 : now + 1.5
        publish(force:true)
        send(Self.commandName,["target":"mail","action":show ? "show":"hide",
                              "frame":NSStringFromRect(app.panel.frame)])
    }
}
