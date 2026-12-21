import Foundation
import SQLite3

/// A Hook can describe a short-lived worker with no desktop thread. Never use
/// a raw event ID as a deep link until its local history has been verified.
enum CodexTarget: Equatable {
    case exact(String), parent(String), project(String)
    case terminal(String), unavailable, ambiguous, missingIndex

    var id: String? {
        switch self {
        case .exact(let id), .parent(let id), .project(let id): return id
        default: return nil
        }
    }
    var title: String {
        switch self {
        case .exact: return "打开此会话"
        case .parent: return "打开所属主会话"
        case .project: return "打开同项目中唯一的本机会话"
        case .terminal: return "终端会话，请右键复制恢复命令"
        case .unavailable: return "本机没有这条会话的可用记录"
        case .ambiguous: return "同一项目有多条会话，无法确定目标"
        case .missingIndex: return "无法读取 Codex 本机会话索引"
        }
    }
    var badge: String? {
        switch self {
        case .exact: return nil
        case .parent: return "主会话"
        case .project: return "同项目"
        case .terminal: return "仅终端"
        case .unavailable: return "无本机记录"
        case .ambiguous: return "多个会话"
        case .missingIndex: return "索引不可用"
        }
    }
}

final class CodexThreads {
    private var db: OpaquePointer?
    static var home: URL {
        #if TEST
        return URL(fileURLWithPath:ProcessInfo.processInfo.environment["HOME"]!).appendingPathComponent(".codex")
        #else
        if let path = ProcessInfo.processInfo.environment["CODEX_HOME"], path.hasPrefix("/") {
            return URL(fileURLWithPath:path)
        }
        return FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".codex")
        #endif
    }

    init(home: URL = CodexThreads.home, history: Bool = false) {
        let prefix = history ? "thread_history" : "state"
        let files = (try? FileManager.default.contentsOfDirectory(at:home,includingPropertiesForKeys:nil)) ?? []
        guard let index = files.filter({
            $0.lastPathComponent.range(of:"^"+prefix+#"_[0-9]+\.sqlite$"#,options:.regularExpression) != nil
        }).max(by:{ $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending })
        else { return }
        let path = FileManager.default.fileExists(atPath:index.path+"-wal") ? index.path : index.absoluteString+"?mode=ro&immutable=1"
        guard sqlite3_open_v2(path,&db,SQLITE_OPEN_READONLY | SQLITE_OPEN_URI,nil) == SQLITE_OK else {
            sqlite3_close(db)
            db = nil
            return
        }
    }
    deinit { sqlite3_close(db) }

    func query(_ sql:String, _ key:String) -> [[String]]? {
        guard let db else { return nil }
        var statement:OpaquePointer?
        defer { sqlite3_finalize(statement) }
        guard sqlite3_prepare_v2(db,sql,-1,&statement,nil) == SQLITE_OK,
              sqlite3_bind_text(statement,1,key,-1,unsafeBitCast(-1,to:sqlite3_destructor_type.self)) == SQLITE_OK else { return nil }
        var rows:[[String]] = []
        while true {
            switch sqlite3_step(statement) {
            case SQLITE_DONE: return rows
            case SQLITE_ROW:
                rows.append((0..<sqlite3_column_count(statement)).map {
                    sqlite3_column_text(statement,$0).map { String(cString:$0) } ?? ""
                })
            default: return nil
            }
        }
    }

    func persisted(_ id:String, path:String) -> Bool {
        guard let uuid = UUID(uuidString:id), uuid.uuidString.lowercased() == id,
              path.hasPrefix("/"), path.hasSuffix("-" + id + ".jsonl") else { return false }
        return FileManager.default.isReadableFile(atPath:path)
    }

    func resolve(_ session:Session) -> CodexTarget {
        guard session.isCodex, let id = session.conversationID else { return .unavailable }
        var candidate = id
        var visited = Set<String>()
        for _ in 0..<16 {
            guard visited.insert(candidate).inserted else { return .unavailable }
            guard let rows = query("SELECT archived, rollout_path, source, originator FROM threads WHERE id = ?",candidate)
            else { return .missingIndex }
            let edge = query("SELECT parent_thread_id FROM thread_spawn_edges WHERE child_thread_id = ?",candidate)?.first?.first
            let attached = query("SELECT attached_thread_parent_id FROM threads WHERE id = ?",candidate)?.first?.first
            if let parent = [edge,attached].compactMap({ $0 }).first(where:{ !$0.isEmpty }) {
                guard let parsed = UUID(uuidString:parent) else { return .unavailable }
                candidate = parsed.uuidString.lowercased()
                continue
            }
            if let row = rows.first {
                guard row[0] == "0", persisted(candidate,path:row[1]) else { return .unavailable }
                // A recorded CLI run can have a rollout without appearing in
                // desktop history. Keep its resume command, never a deep link.
                if row[3] == "codex-tui" || row[2] == "cli" { return .terminal(candidate) }
                guard row[2] == "vscode", row[3] == "Codex Desktop" else { return .unavailable }
                return candidate == id ? .exact(candidate) : .parent(candidate)
            }
            // A missing worker has no direct URL. Only offer a labelled
            // alternative for a single recent, non-archived thread in the
            // exact directory. Do not guess by title or recency alone.
            guard candidate == id, session.lastEvent == "SessionEnd",
                  let path = session.workspacePath, path.hasPrefix("/"), path != "/",
                  path != FileManager.default.homeDirectoryForCurrentUser.path,
                  let stamp = session.updatedAt else { return .unavailable }
            guard let matches = query("""
                SELECT id, rollout_path, created_at, updated_at FROM threads
                WHERE cwd = ? AND archived = 0
                  AND source = 'vscode' AND originator = 'Codex Desktop' LIMIT 2
                """,path) else { return .missingIndex }
            guard matches.count <= 1 else { return .ambiguous }
            guard let match = matches.first, persisted(match[0],path:match[1]),
                  let created = Double(match[2]), let updated = Double(match[3]),
                  created <= stamp, updated + 60 >= (session.createdAt ?? stamp) else { return .unavailable }
            return .project(match[0])
        }
        return .unavailable
    }
}
