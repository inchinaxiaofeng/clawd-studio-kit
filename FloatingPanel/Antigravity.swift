import AppKit
import ApplicationServices
import SQLite3

/// Gemini's regular chats and its Antigravity view use different ID spaces.
/// Follow only the application's own sidebar links, never a constructed chat URL.
enum Antigravity {
    enum Failure: String, Error {
        case permission = "请在系统设置的辅助功能中允许 Clawd Float"
        case unavailable = "未能打开 Gemini 的 Antigravity 视图"
        case missing = "侧栏未找到此会话，请展开项目或右键复制恢复命令"
        case unconfirmed = "未能确认会话切换，已保留未读状态"
    }

    static func rootID(_ id: UUID, database: URL) -> UUID {
        var db: OpaquePointer?
        defer { sqlite3_close(db) }
        let flags = SQLITE_OPEN_READONLY | SQLITE_OPEN_URI
        // When the writer closes, its WAL and shared-memory sidecars disappear.
        // Read a short-lived snapshot in that case without creating sidecars.
        let wal = database.path + "-wal"
        let path = FileManager.default.fileExists(atPath:wal)
            ? database.path : database.absoluteString + "?mode=ro&immutable=1"
        guard sqlite3_open_v2(path, &db, flags, nil) == SQLITE_OK else { return id }
        var stmt: OpaquePointer?
        defer { sqlite3_finalize(stmt) }
        let sql = "SELECT parent_conversation_id FROM conversation_summaries WHERE conversation_id = ?"
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK else { return id }
        var visited: Set<UUID> = [id]
        var current = id
        for _ in 0..<16 {
            sqlite3_reset(stmt)
            sqlite3_bind_text(stmt, 1, current.uuidString.lowercased(), -1, unsafeBitCast(-1, to: sqlite3_destructor_type.self))
            guard sqlite3_step(stmt) == SQLITE_ROW, let raw = sqlite3_column_text(stmt, 0),
                  let parent = UUID(uuidString:String(cString:raw)) else { return current }
            guard visited.insert(parent).inserted else { return id }
            current = parent
        }
        return id
    }

    static func conversation(_ url: URL, on page: URL) -> UUID? {
        guard page.scheme == "http", page.host == "127.0.0.1", page.port != nil,
              url.scheme == page.scheme, url.host == page.host, url.port == page.port,
              url.user == nil, url.password == nil else { return nil }
        let parts = url.pathComponents
        guard parts.count == 3, parts[1] == "c" else { return nil }
        return UUID(uuidString:parts[2])
    }

    private static func attribute(_ node: AXUIElement, _ name: String) -> AnyObject? {
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(node, name as CFString, &value) == .success else { return nil }
        return value
    }
    private static func children(_ node: AXUIElement) -> [AXUIElement] {
        attribute(node,"AXChildren") as? [AXUIElement] ?? []
    }
    private static func address(_ node: AXUIElement) -> URL? {
        let value = attribute(node,"AXURL")
        return (value as? URL) ?? (value as? String).flatMap(URL.init(string:))
    }
    private static func webArea(_ node: AXUIElement, depth: Int = 7) -> AXUIElement? {
        guard depth > 0 else { return nil }
        let role = attribute(node,"AXRole") as? String
        if role == "AXWebArea" { return node }
        guard ["AXWindow","AXGroup","AXScrollArea","AXSplitGroup"].contains(role ?? "") else { return nil }
        for child in children(node).prefix(10) {
            if let web = webArea(child,depth:depth-1) { return web }
        }
        return nil
    }
    private static func toolbarButton(_ window: AXUIElement, _ name: String) -> AXUIElement? {
        for toolbar in children(window) where attribute(toolbar,"AXRole") as? String == "AXToolbar" {
            for button in children(toolbar) where attribute(button,"AXIdentifier") as? String == name {
                return button
            }
        }
        return nil
    }
    // Only traverse the sidebar. No AXTitle, AXValue or message content is read.
    private static func find(_ wanted: UUID, in node: AXUIElement, page: URL, depth: Int = 6) -> AXUIElement? {
        let role = attribute(node,"AXRole") as? String
        if role == "AXLink", let link = address(node), conversation(link,on:page) == wanted { return node }
        guard depth > 0, role == "AXGroup" || role == "AXList" else { return nil }
        for item in children(node) {
            if let hit = find(wanted,in:item,page:page,depth:depth-1) { return hit }
        }
        return nil
    }

    static func select(pid: pid_t, target: UUID) async throws {
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.8)
        var switched = false
        var pressed = false
        var attempts = 0
        for _ in 0..<32 {
            try Task.checkCancellation()
            if let window = (attribute(app,"AXWindows") as? [AXUIElement])?.first {
                if let toggle = toolbarButton(window,"codeModeSwitcherButton") {
                    if !switched && !pressed {
                        guard AXUIElementPerformAction(toggle,kAXPressAction as CFString) == .success else {
                            throw Failure.unavailable
                        }
                        switched = true
                    }
                } else if toolbarButton(window,"codeModeExitButton") != nil,
                          let web = webArea(window), let page = address(web),
                          page.scheme == "http", page.host == "127.0.0.1", page.port != nil {
                    if conversation(page,on:page) == target { return }
                    if !pressed, let sidebar = children(web).first {
                        attempts += 1
                        if let row = find(target,in:sidebar,page:page) {
                            guard AXUIElementPerformAction(row,kAXPressAction as CFString) == .success else {
                                throw Failure.unconfirmed
                            }
                            pressed = true
                        } else if attempts >= 5 { throw Failure.missing }
                    }
                }
            }
            try await Task.sleep(for:.milliseconds(150))
        }
        throw pressed ? Failure.unconfirmed : Failure.unavailable
    }

    @MainActor static func open(_ id: UUID) async throws -> UUID {
        guard let installed = NSWorkspace.shared.urlForApplication(withBundleIdentifier:"com.google.GeminiMacOS") else {
            throw Failure.unavailable
        }
        guard AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt":true] as CFDictionary) else {
            throw Failure.permission
        }
        let configuration = NSWorkspace.OpenConfiguration()
        configuration.activates = true
        let client = try await NSWorkspace.shared.openApplication(at:installed,configuration:configuration)
        let database = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".gemini/antigravity/conversation_summaries.db")
        let target = rootID(id,database:database)
        try await select(pid:client.processIdentifier,target:target)
        return target
    }
}
