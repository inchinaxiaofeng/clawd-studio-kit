import AppKit
import SwiftUI

struct Session: Decodable, Identifiable, Equatable {
    let id: String
    let status: String
    var source: String?
    var workspace: String?
    var workspacePath: String?
    var createdAt: Double?
    var lastEvent: String?
    var target: CodexTarget?
    var inputRequested = false
    var waiting: Bool {
        inputRequested || ["WAITING_FOR_INPUT","WAITING_FOR_USER","WAITING_INPUT","AWAITING_USER_INPUT","WAITING_FOR_APPROVAL"].contains(status)
            || lastEvent == "PermissionRequest"
    }
    enum CodingKeys: String, CodingKey {
        case id, status, source, workspace, workspacePath, createdAt, lastEvent, task, unread, statusSince, updatedAt
    }
    var task: String?
    var unread: Bool?
    var statusSince: Double?
    var updatedAt: Double?
    var active: Bool { !waiting && (status == "RUNNING" || status == "BG_WAIT") }
    var label: String {
        if waiting { return lastEvent == "PermissionRequest" || status == "WAITING_FOR_APPROVAL" ? "待批准" : "待回复" }
        switch status {
        case "RUNNING": return "运行中"
        case "BG_WAIT": return "后台中"
        case "DONE": return "已完成"
        case "ERROR": return "出错"
        case "CANCELED": return "已中断"
        default: return "空闲"
        }
    }
    var project: String { (workspace as NSString?)?.lastPathComponent ?? "" }
    var isCodex: Bool { source == "codex" || (source == nil && id.hasPrefix("codex:")) }
    var client: String { isCodex ? "Codex" : "Antigravity" }

    // Only the local tracker prefix is stripped. Never use a URL supplied by
    // the event itself, or substitute a potentially ambiguous project name.
    var conversationID: String? {
        let raw = isCodex && id.hasPrefix("codex:") ? String(id.dropFirst(6)) : id
        guard let uuid = UUID(uuidString:raw), uuid.uuidString.lowercased() == raw.lowercased()
        else { return nil }
        return uuid.uuidString.lowercased()
    }
    var link: URL? {
        guard isCodex, let uuid = target?.id else { return nil }
        return URL(string:"codex://threads/" + uuid)
    }
    var resumeCommand: String? {
        guard let uuid = conversationID, isCodex || source == "antigravity" || source == nil else { return nil }
        if case .terminal(let id) = target { return "codex resume " + id }
        if isCodex { return target?.id.map { "codex resume " + $0 } }
        let bundled = "/Applications/Gemini.app/Contents/Helpers/agy"
        let agy = FileManager.default.isExecutableFile(atPath:bundled) ? bundled : "agy"
        return agy + " --conversation " + uuid
    }
}

struct Todo: Codable, Identifiable, Equatable {
    let id: Int
    var title: String
    var priority: String
    var status: String
    var due_time: String
    var is_daily: Int
    var pomo_count: Int
    var due_state: String?
    var done: Bool { status == "done" }
}

struct Snapshot: Decodable, Equatable {
    var sessions: [Session] = []
    var todos: [Todo] = []
    var waiting: Int { sessions.filter(\.waiting).count }
    var running: Int { sessions.filter(\.active).count }
    var unread: Int { sessions.filter { $0.unread == true }.count }
    var remaining: Int { todos.filter { !$0.done }.count }
}

struct Draft: Equatable {
    var original: Todo?
    var title = ""
    var priority = "P1"
    var due = ""
    var daily = false
    init(_ todo: Todo? = nil) {
        original = todo
        if let todo {
            title = todo.title
            priority = todo.priority
            due = todo.due_time
            daily = todo.is_daily != 0
        }
    }
    var valid: Bool {
        !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
        (due.isEmpty || due.range(of: #"^([01][0-9]|2[0-3]):[0-5][0-9]$"#, options: .regularExpression) != nil)
    }
}

enum Tab: String { case sessions = "会话", todos = "待办" }
enum Mode { case compact, expanded }

struct Focus {
    let id: Int
    let end: Date
    func clock(_ now: Date) -> String {
        let secs = max(0, Int(ceil(end.timeIntervalSince(now))))
        return String(format: "%02d:%02d", secs / 60, secs % 60)
    }
}

final class LocalOnly: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

struct Service {
    private let monitor = InputMonitor()
    #if TEST
    static let base = URL(string: "http://127.0.0.1:\(CommandLine.arguments[1])/")!
    #else
    static let base = URL(string: "http://127.0.0.1:23338/")!
    #endif
    private let client = URLSession(configuration: .ephemeral, delegate: LocalOnly(), delegateQueue: nil)

    func request(_ path: String, _ payload: [String:Any]? = nil) async throws -> Data {
        var req = URLRequest(url: Self.base.appendingPathComponent("api/" + path),
                             cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 5)
        if let payload {
            req.httpMethod = "POST"
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: payload)
        }
        let (data, response) = try await client.data(for: req)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        return data
    }
    func snapshot() async throws -> Snapshot {
        var snapshot = try JSONDecoder().decode(Snapshot.self, from: await request("state"))
        snapshot.sessions = await monitor.enrich(snapshot.sessions)
        return snapshot
    }
    func post(_ path: String, _ payload: [String:Any]) async throws {
        struct Reply: Decodable { let ok: Bool }
        guard try JSONDecoder().decode(Reply.self, from: await request(path, payload)).ok
        else { throw URLError(.badServerResponse) }
    }

    // The existing HUD has no edit endpoint. Reuse the installed backend's
    // update_task, passing data via stdin so titles never appear in process lists.
    func update(_ todo: Todo) async throws {
        let input = try JSONEncoder().encode(todo)
        try await Task.detached {
            let p = Process()
            let pipe = Pipe()
            let paths = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
            guard let python = paths.first(where: { FileManager.default.isExecutableFile(atPath: $0) })
            else { throw URLError(.fileDoesNotExist) }
            p.executableURL = URL(fileURLWithPath: python)
            p.arguments = ["-IB", "-c", """
                import json, sys
                from pathlib import Path
                sys.path.insert(0, str(Path.home()/'.gemini/config/scripts'))
                import clawd_daily_db as db
                t = json.load(sys.stdin)
                db.update_task(t['id'], t['title'], t['priority'], t['due_time'], bool(t['is_daily']))
                """]
            p.standardInput = pipe
            p.standardError = FileHandle.nullDevice
            try p.run()
            try pipe.fileHandleForWriting.write(contentsOf: input)
            try pipe.fileHandleForWriting.close()
            p.waitUntilExit()
            guard p.terminationStatus == 0 else { throw URLError(.cannotWriteToFile) }
        }.value
    }
}

@MainActor
final class Board: ObservableObject {
    let service = Service()
    @Published var state = Snapshot()
    @Published var enlarged = false
    @Published var reportPrompt = false
    @Published var generating = false
    @Published var mode: Mode = .compact
    @Published var tab: Tab = .sessions
    @Published var online: Bool?
    @Published var saving = false
    @Published var draft: Draft?
    @Published var deleteTarget: Todo?
    @Published var focus: Focus?
    @Published var message: String?
    @Published var notice: String?
    @Published var maxHeight: CGFloat = 610
    #if TEST
    var openConversation: (URL) -> Bool = { _ in false }
    var openAgent: (UUID) async throws -> UUID = { _ in throw Antigravity.Failure.unavailable }
    #else
    var openAgent: (UUID) async throws -> UUID = { try await Antigravity.open($0) }
    var openConversation: (URL) -> Bool = { url in
        let desktop = NSWorkspace.shared
        guard let handler = desktop.urlForApplication(toOpen:url),
              let bundleID = Bundle(url:handler)?.bundleIdentifier else { return false }
        return url.scheme == "codex" && bundleID == "com.openai.codex" && desktop.open(url)
    }
    #endif
    var layout: () -> Void = {}
    var showEditor: () -> Void = {}
    var dismiss: () -> Void = {}
    @Published var mail: MailPresence?
    var toggleMail: () -> Void = {}
    var openingClawd: () -> Void = {}
    private var notices: [String] = []
    var reposition: () -> Void = {}
    var drag: (NSEvent) -> Void = { _ in }
    private var messageTask: Task<Void, Never>?
    private var noticeTask: Task<Void, Never>?
    private var loading = false
    private var revision = 0
    let token = UUID().uuidString
    private let prefs = UserDefaults.standard
    private var ranks: [Int] = []
    init() {
        #if !TEST
        ranks = prefs.array(forKey: "todoOrder") as? [Int] ?? []
        if let raw = prefs.string(forKey: "tab"), let saved = Tab(rawValue: raw) { tab = saved }
        #endif
    }

    var rows: [Todo] {
        state.todos.sorted { a,b in
            if a.done != b.done { return b.done }
            if a.priority != b.priority { return a.priority < b.priority }
            return (ranks.firstIndex(of:a.id) ?? Int.max) < (ranks.firstIndex(of:b.id) ?? Int.max)
        }
    }
    var size: NSSize {
        if mode == .compact {
            // Reserve one fixed slot for each participant, keeping the
            // envelope stationary even during a completion announcement.
            let width: CGFloat = 214 + (mail == nil ? 0 : 70) + (focus == nil ? 0 : 54)
            return NSSize(width:width, height:notice == nil || mail?.expanded == true ? 38 : 60)
        }
        let rowHeight: Int
        if tab == .sessions {
            rowHeight = state.sessions.reduce(0) { $0 + (($1.task?.count ?? 0) > 16 ? 78 : 60) }
        } else {
            rowHeight = state.todos.reduce(0) { $0 + ($1.title.count > 18 ? 79 : 62) }
        }
        let list = max(110, min(435, rowHeight))
        var h = CGFloat(list + 110 + (tab == .todos ? 33 : 0))
        if draft != nil { h += 94 }
        if focus != nil { h += 38 }
        if deleteTarget != nil { h += 45 }
        if message != nil || notice != nil || online == false { h += 35 }
        if reportPrompt { h += 90 }
        if enlarged { return NSSize(width:540,height:maxHeight) }
        return NSSize(width: 380, height: min(h, maxHeight))
    }
    func reveal() {
        if state.waiting > 0 && draft == nil && deleteTarget == nil { select(.sessions) }
        else { setMode(.expanded) }
    }
    func toggleSize() { enlarged.toggle(); layout() }
    func select(_ tab: Tab) {
        if tab != self.tab && draft != nil { hint("请先保存或取消编辑"); return }
        self.tab = tab
        deleteTarget = nil
        #if !TEST
        prefs.set(tab.rawValue, forKey: "tab")
        #endif
        setMode(.expanded)
    }
    func setMode(_ value: Mode) {
        if value == .compact { reportPrompt = false }
        if mode == .compact && value != .compact { openingClawd() }
        mode = value
        layout()
    }
    func hint(_ value: String) {
        message = value
        layout()
        messageTask?.cancel()
        messageTask = Task {
            try? await Task.sleep(for: .seconds(3))
            guard !Task.isCancelled else { return }
            message = nil
            layout()
        }
    }
    func announce(_ value: String) {
        guard value != notice && !notices.contains(value) else { return }
        if notice != nil {
            if notices.count == 4 { notices.removeFirst() }
            notices.append(value)
            return
        }
        notice = value
        layout()
        noticeTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(3))
            guard !Task.isCancelled else { return }
            self?.advanceNotice()
        }
    }
    func advanceNotice() {
        noticeTask?.cancel()
        notice = nil
        if notices.isEmpty { layout() } else { announce(notices.removeFirst()) }
    }
    func apply(_ next: Snapshot) {
        for pending in next.sessions where pending.waiting && !state.sessions.contains(where:{ $0.id == pending.id && $0.waiting }) {
            announce("\(pending.project.isEmpty ? pending.client : pending.project) · \(pending.label)")
        }
        for finished in next.sessions.filter({ s in
            (s.status == "DONE" || s.status == "ERROR") &&
            state.sessions.contains(where: { $0.id == s.id && ($0.active || $0.waiting) })
        }) {
            announce("\(finished.client) · \(finished.project) \(finished.label)")
        }
        if next != state {
            state = next
            if let f = focus, !next.todos.contains(where: { $0.id == f.id }) { focus = nil }
            layout()
        }
        if online != true { online = true; layout() }
    }
    func refresh() async {
        guard !loading, !saving else { return }
        loading = true
        defer { loading = false }
        let version = revision
        do {
            let next = try await service.snapshot()
            if version == revision { apply(next) }
        } catch {
            if version == revision && online != false { online = false; layout() }
        }
    }
    func mutate(_ action: @escaping @MainActor () async throws -> Void) async {
        guard !saving else { return }
        saving = true
        revision += 1
        defer { saving = false; layout() }
        do {
            try await action()
            do { apply(try await service.snapshot()) } catch { online = false }
        } catch { hint("操作未确认，请检查连接和列表状态") }
    }

    func edit(_ todo: Todo? = nil) {
        guard draft == nil, !saving, deleteTarget == nil else { return }
        select(.todos)
        draft = Draft(todo)
        layout()
        showEditor()
    }
    func cancel() { draft = nil; deleteTarget = nil; layout() }
    func save() async {
        guard let d = draft, d.valid else { return }
        let title = d.title.trimmingCharacters(in: .whitespacesAndNewlines)
        await mutate { [self] in
            if var t = d.original {
                guard state.todos.contains(t) else { hint("待办已变更，请重新打开编辑"); return }
                t.title = title; t.priority = d.priority; t.due_time = d.due; t.is_daily = d.daily ? 1 : 0
                try await service.update(t)
            } else {
                let text = d.due.isEmpty ? title : "\(d.due) \(title)"
                try await service.post("todo/add", ["title":text, "prio":d.priority, "is_daily":d.daily])
            }
            draft = nil
        }
    }
    func toggle(_ t: Todo) async {
        await mutate { [self] in try await service.post("todo/toggle", ["id":t.id]) }
    }
    func remove() async {
        guard let t = deleteTarget else { return }
        await mutate { [self] in
            try await service.post("todo/delete", ["id":t.id])
            deleteTarget = nil
        }
    }
    func jump(_ s: Session) async {
        guard !saving else { return }
        var parent = false
        if s.isCodex {
            let target = CodexThreads().resolve(s)
            guard target == s.target else { hint("会话状态已变化，请刷新后重试"); await refresh(); return }
            guard let url = s.link else { hint(target.title); return }
            guard openConversation(url) else {
                hint("未能打开会话，请右键复制恢复命令")
                return
            }
        } else if !s.isCodex, s.source == "antigravity" || s.source == nil,
                  let raw = s.conversationID, let id = UUID(uuidString:raw) {
            saving = true
            defer { saving = false }
            do {
                let selected = try await openAgent(id)
                parent = selected != id
            } catch let reason as Antigravity.Failure {
                hint(reason.rawValue)
                return
            } catch {
                hint("未能打开 Antigravity，请右键复制恢复命令")
                return
            }
        } else {
            hint("无法识别会话 ID")
            return
        }
        messageTask?.cancel()
        message = nil
        dismiss()
        if case .project = s.target {
            announce("已请求打开同项目会话，原卡片保留未读")
            return
        }
        if case .parent = s.target { announce("已请求打开所属主会话") }
        if parent { announce("已定位到子任务所属的主会话") }
        // An empty workspace marks just this card read without invoking the
        // server's title-based AppleScript, which could steal focus back.
        if s.unread == true {
            await mutate { [self] in
                try await service.post("session/focus", ["id":s.id, "workspace":""])
            }
        }
    }
    func focusProject(_ s: Session) async {
        await mutate { [self] in
            try await service.post("session/focus", ["id":s.id, "workspace":s.workspace ?? ""])
        }
    }
    func move(_ id: Int, to priority: String, before: Int? = nil, after: Bool = false) async {
        guard var t = state.todos.first(where: { $0.id == id }), before != id, !saving, draft == nil else { return }
        await mutate { [self] in
            if t.priority != priority {
                t.priority = priority
                try await service.update(t)
            }
            ranks = rows.map(\.id).filter { $0 != id }
            let index = before.flatMap { ranks.firstIndex(of:$0) } ?? 0
            ranks.insert(id, at:min(index + (after ? 1 : 0), ranks.count))
            #if !TEST
            prefs.set(ranks, forKey:"todoOrder")
            #endif
            objectWillChange.send()
        }
    }
    func drop(_ items: [String], priority: String, before: Int? = nil, after: Bool = false) -> Bool {
        guard let item = items.first, item.hasPrefix(token + ":"), let id = Int(item.dropFirst(token.count+1)),
              let t = state.todos.first(where: { $0.id == id }), !t.done, draft == nil else { return false }
        Task { await move(id, to: priority, before: before, after: after) }
        return true
    }
    func tick() async {
        guard !saving, let f = focus, f.end <= Date() else { return }
        focus = nil
        announce("专注完成 · 休息一下")
        await mutate { [self] in try await service.post("todo/pomo", ["id":f.id]) }
    }
    #if TEST
    var openDocument: (URL) -> Bool = { _ in false }
    var generate: (String) async -> Bool = { _ in false }
    #else
    var openDocument: (URL) -> Bool = { NSWorkspace.shared.open($0) }
    var generate: (String) async -> Bool = { day in
        await Task.detached(priority:.utility) {
            let process = Process()
            process.executableURL = FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent(".local/bin/clawd-daily-recap")
            process.arguments = ["--date",day,"--skip-if-exists","--no-notify"]
            var env = ProcessInfo.processInfo.environment
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "/usr/bin:/bin")
            process.environment = env
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            do { try process.run() } catch { return false }
            process.waitUntilExit()
            return process.terminationStatus == 0
        }.value
    }
    #endif
    var reportDirectory: URL {
        #if TEST
        return URL(fileURLWithPath:ProcessInfo.processInfo.environment["CLAWD_DAILY_DIR"]!)
        #else
        struct Settings: Decodable { let daily_dir: String? }
        let config = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/clawd-studio/config.json")
        let settings = try? JSONDecoder().decode(Settings.self, from: Data(contentsOf: config))
        let dir = ((settings?.daily_dir ?? "~/clawd-daily") as NSString).expandingTildeInPath
        return URL(fileURLWithPath:dir)
        #endif
    }
    var todayReport: URL {
        let format = DateFormatter()
        format.locale = Locale(identifier:"en_US_POSIX")
        format.dateFormat = "yyyy-MM-dd"
        return reportDirectory.appendingPathComponent(format.string(from:Date()) + ".html")
    }
    func feedback(_ text:String) {
        if mode == .compact { announce(text) } else { hint(text) }
    }
    func openReport() {
        guard !generating else { return }
        let file = todayReport
        if FileManager.default.fileExists(atPath:file.path) {
            reportPrompt = false
            if openDocument(file) { dismiss() } else { hint("日报打开失败，请检查浏览器设置") }
        } else {
            reportPrompt.toggle()
            layout()
        }
    }
    func generateReport() async {
        guard reportPrompt, !generating else { return }
        reportPrompt = false
        generating = true
        layout()
        defer { generating = false; layout() }
        let file = todayReport
        guard await generate(file.deletingPathExtension().lastPathComponent) else {
            feedback("生成失败，请检查日报脚本和 Codex 登录状态")
            return
        }
        let md = file.deletingPathExtension().appendingPathExtension("md")
        let result = FileManager.default.fileExists(atPath:file.path) ? file : md
        guard FileManager.default.fileExists(atPath:result.path), openDocument(result) else {
            feedback("未能打开日报，请检查日报目录")
            return
        }
        feedback("日报已打开")
    }
}
