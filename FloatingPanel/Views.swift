import SwiftUI
import AppKit

// Use the property wrapper even on SDKs that also export a State macro.
private typealias LocalState<Value> = SwiftUI.State<Value>

private let coral = Color(red:0.94, green:0.39, blue:0.22)
private let mint = Color(red:0.13, green:0.71, blue:0.52)
private let gold = Color(red:0.92, green:0.60, blue:0.12)
private let levels = ["P0", "P1", "P2"]
private func ink(_ priority: String) -> Color {
    priority == "P0" ? .red : (priority == "P1" ? .orange : .secondary)
}

private struct Mark: View {
    var body: some View {
        Canvas { context, size in
            context.scaleBy(x: size.width/24, y: size.height/18)
            func block(_ x:CGFloat, _ y:CGFloat, _ w:CGFloat, _ h:CGFloat, _ r:CGFloat, _ color:Color = coral) {
                context.fill(Path(roundedRect: CGRect(x:x,y:y,width:w,height:h),cornerRadius:r), with:.color(color))
            }
            block(3,1,18,12,3)
            block(0,4,3,6,1); block(21,4,3,6,1)
            for i in [5,9,13,17] { block(CGFloat(i),12,2.4,5,1) }
            for i in [8,14] { block(CGFloat(i),5,2,3,1,.black) }
        }.frame(width:22,height:17)
    }
}

private struct Handle: NSViewRepresentable {
    var board: Board
    var click: () -> Void = {}
    final class Zone: NSView {
        var handle: Handle?
        var down: NSEvent?
        override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
        override func resetCursorRects() { addCursorRect(bounds, cursor:.openHand) }
        override func mouseDown(with event:NSEvent) { down = event }
        override func mouseDragged(with event:NSEvent) {
            guard let start = down else { return }
            let a = start.locationInWindow, b = event.locationInWindow
            guard hypot(a.x-b.x,a.y-b.y) > 3 else { return }
            down = nil
            handle?.board.drag(start)
        }
        override func mouseUp(with event:NSEvent) {
            if down != nil { handle?.click() }
            down = nil
        }
    }
    func makeNSView(context:Context) -> Zone { Zone() }
    func updateNSView(_ view:Zone, context:Context) { view.handle = self }
}

private struct ClockLabel: View {
    var focus: Focus
    var body: some View {
        TimelineView(.periodic(from:.now,by:1)) { t in
            Text(focus.clock(t.date)).monospacedDigit()
        }
    }
}

private func countText(_ value:Int) -> String { value > 99 ? "99+" : String(value) }

private struct MailSlot: View {
    @ObservedObject var board: Board
    @LocalState private var over = false
    var body: some View {
        if let mail = board.mail {
            Button { board.toggleMail() } label: {
                HStack(spacing:5) {
                    Image(systemName:mail.online ? (mail.unread > 0 ? "envelope.fill" : "envelope") : "wifi.slash")
                        .foregroundStyle(mail.online ? Color.blue : .secondary)
                    Text(mail.online ? countText(mail.unread) : "—").foregroundStyle(.primary)
                }
                .frame(minWidth:52,minHeight:board.mode == .compact ? 26 : 30).padding(.horizontal,2)
                .background(Color.blue.opacity(mail.expanded ? 0.23 : (over ? 0.15 : 0.06)),in:Capsule())
                .contentShape(Rectangle())
            }.buttonStyle(.plain)
            .font(.system(size:12,weight:.semibold,design:.rounded)).monospacedDigit()
            .onHover { over = $0 }
            .help(mail.expanded ? "收起 Agent Mail" : "打开 Agent Mail · ⌘3")
            .accessibilityLabel("Agent Mail，未读 \(mail.unread)")
        }
    }
}

private struct Island: View {
    @ObservedObject var board: Board
    var body: some View {
        VStack(spacing:0) {
            HStack(spacing:0) {
                HStack(spacing:12) {
                    if board.state.waiting > 0 {
                        Label(countText(board.state.waiting),systemImage:"questionmark.bubble.fill")
                            .labelStyle(IslandLabel(tint:.orange)).foregroundStyle(.orange)
                    } else { Mark() }
                    if board.online == false {
                        Label("重连中",systemImage:"wifi.slash").foregroundStyle(.orange)
                    } else {
                        Label(countText(board.state.running),systemImage:"waveform")
                            .foregroundStyle(.primary).labelStyle(IslandLabel(tint:.teal))
                        Label(countText(board.state.unread),systemImage:"tray.fill")
                            .labelStyle(IslandLabel(tint:board.state.unread > 0 ? .orange : .secondary))
                        Label(countText(board.state.remaining),systemImage:"checklist")
                            .labelStyle(IslandLabel(tint:.primary))
                    }
                    if let f = board.focus { ClockLabel(focus:f).foregroundStyle(.orange) }
                }
                .lineLimit(1).minimumScaleFactor(0.85)
                .padding(.horizontal,12).frame(maxWidth:.infinity,maxHeight:.infinity)
                .overlay(Handle(board:board) { board.reveal() })
                .help(board.state.waiting > 0 ? "\(board.state.waiting) 个会话等你处理 · 点击查看" : "Clawd Studio · 运行、未读、待办 · 单击展开")
                .accessibilityElement(children:.ignore)
                .accessibilityLabel("等你处理 \(board.state.waiting)，运行 \(board.state.running)，未读 \(board.state.unread)，待办 \(board.state.remaining)")
                .accessibilityAction { board.reveal() }
                if board.mail != nil {
                    Divider().frame(height:16)
                    MailSlot(board:board).frame(width:63).padding(.trailing,6)
                }
            }.frame(height:38)
            if let text = board.notice, board.mail?.expanded != true {
                Text(text).font(.system(size:11,weight:.medium)).lineLimit(1).truncationMode(.middle)
                    .padding(.horizontal,14).padding(.bottom,8)
                    .frame(maxWidth:.infinity)
                    .overlay(Handle(board:board) { board.reveal() })
            }
        }
        .font(.system(size:12,weight:.semibold,design:.rounded)).monospacedDigit()
        .foregroundStyle(.primary)
    }
}

private struct IslandLabel: LabelStyle {
    let tint:Color
    func makeBody(configuration:Configuration) -> some View {
        HStack(spacing:4) {
            configuration.icon.foregroundStyle(tint)
            configuration.title.contentTransition(.numericText())
        }
    }
}

private struct CompactLabel: LabelStyle {
    func makeBody(configuration:Configuration) -> some View {
        HStack(spacing:4) { configuration.icon; configuration.title }
    }
}

private struct Glyph: View {
    let icon: String
    let tip: String
    var color: Color = .secondary
    let action: () -> Void
    @LocalState private var over = false
    var body: some View {
        Button(action:action) {
            Image(systemName:icon).font(.system(size:12,weight:.semibold))
                .foregroundStyle(color).frame(width:25,height:25)
                .background(.primary.opacity(over ? 0.09 : 0),in:RoundedRectangle(cornerRadius:7))
                .contentShape(Rectangle())
        }.buttonStyle(.plain).onHover { over = $0 }.help(tip).accessibilityLabel(tip)
    }
}

private struct Heading: View {
    @ObservedObject var board: Board
    func segment(_ tab: Tab, _ n: Int) -> some View {
        Button { board.select(tab) } label: {
            Text(tab == .sessions && board.state.waiting > 0 ? "待处理 \(countText(board.state.waiting))" : "\(tab.rawValue) \(n)").monospacedDigit()
                .font(.system(size:12,weight:board.tab == tab ? .semibold : .regular))
                .foregroundStyle(board.tab == tab ? Color.primary : Color.secondary)
                .frame(width:63,height:25)
                .background(board.tab == tab ? Color(nsColor:.controlBackgroundColor).opacity(0.62) : .clear,
                            in:RoundedRectangle(cornerRadius:8))
                .contentShape(Rectangle())
        }.buttonStyle(.plain)
    }
    var body: some View {
        HStack(spacing:5) {
            HStack(spacing:6) {
                Mark()
                Text("CLAWD STUDIO").font(.system(size:11,weight:.heavy,design:.rounded)).tracking(0.8)
                Spacer(minLength:0)
            }.frame(height:34).overlay(Handle(board:board,click:board.dismiss)).help("单击收起 · 拖动移位")
            HStack(spacing:1) {
                segment(.sessions, board.state.running)
                segment(.todos, board.state.remaining)
            }.padding(3).background(.primary.opacity(0.055),in:RoundedRectangle(cornerRadius:11))
            Glyph(icon:"chevron.up",tip:"收成灵动岛  Esc") { board.dismiss() }
        }
    }
}

private struct Tile: ViewModifier {
    var accent: Color? = nil
    @LocalState private var over = false
    @Environment(\.colorScheme) var scheme
    func body(content: Content) -> some View {
        content.padding(.horizontal,11).padding(.vertical,9)
            .frame(maxWidth:.infinity,alignment:.leading)
            .background(Color(nsColor:.controlBackgroundColor).opacity(scheme == .dark ? 0.33 : 0.44),in:RoundedRectangle(cornerRadius:13))
            .overlay(RoundedRectangle(cornerRadius:13).strokeBorder(accent ?? (over ? coral.opacity(0.6) : .primary.opacity(0.09))))
            .contentShape(Rectangle()).onHover { over = $0 }
    }
}

private struct SessionTile: View {
    let session: Session
    let board: Board
    var tint: Color {
        if session.waiting { return .orange }
        switch session.status {
        case "ERROR": return .red
        case "DONE": return mint
        default: return session.active ? coral : .secondary
        }
    }
    var body: some View {
        Button { Task { await board.jump(session) } } label: {
            HStack(alignment:.top,spacing:9) {
                Image(systemName:session.waiting ? "bubble.left.fill" : session.active ? "waveform" : (session.status == "ERROR" ? "exclamationmark.circle.fill" : "bubble.left.fill"))
                    .foregroundStyle(tint).frame(width:23,height:23).background(tint.opacity(0.1),in:Circle())
                VStack(alignment:.leading,spacing:5) {
                    HStack(spacing:5) {
                        Text(session.client).fontWeight(.semibold)
                        Text(session.project).lineLimit(1).truncationMode(.middle).foregroundStyle(.secondary)
                        Spacer(minLength:2)
                        if session.unread == true { Circle().fill(coral).frame(width:6,height:6) }
                        if let badge = session.target?.badge {
                            Text(badge).foregroundStyle(.secondary).fixedSize()
                        }
                        Text(session.label).foregroundStyle(tint).fontWeight(.medium)
                        Image(systemName:session.isCodex && session.link == nil ? "info.circle" : "arrow.up.right")
                            .font(.system(size:10,weight:.medium)).foregroundStyle(.secondary)
                    }.font(.system(size:11))
                    HStack(alignment:.bottom,spacing:6) {
                        Text(session.task.flatMap { $0.isEmpty ? nil : $0 } ?? "等待新任务")
                            .font(.system(size:13,weight:.medium)).lineLimit(2).multilineTextAlignment(.leading)
                        Spacer(minLength:1)
                        if let since = session.statusSince ?? session.updatedAt {
                            let date = Date(timeIntervalSince1970:since)
                            Text(date,style:session.active ? .timer : .time)
                                .font(.system(size:10,design:.monospaced)).foregroundStyle(.secondary)
                                .frame(width:57,alignment:.trailing).lineLimit(1)
                        }
                    }
                }
            }.modifier(Tile(accent:session.waiting ? gold : session.unread == true ? coral.opacity(0.65) : nil))
        }.buttonStyle(.plain)
         .help((session.target?.title ?? "打开此会话") + " · 右键查看更多操作")
         .contextMenu {
             Button(session.target?.title ?? "打开此会话") { Task { await board.jump(session) } }
                 .disabled(session.isCodex && session.link == nil)
             if let link = session.link {
                 Button("复制目标会话链接") {
                     NSPasteboard.general.clearContents()
                     NSPasteboard.general.setString(link.absoluteString,forType:.string)
                 }
             }
             if let id = session.conversationID {
                 Button("复制会话 ID") {
                     NSPasteboard.general.clearContents()
                     NSPasteboard.general.setString(id,forType:.string)
                 }
             }
             if let command = session.resumeCommand {
                 Button("复制恢复命令") {
                     NSPasteboard.general.clearContents()
                     NSPasteboard.general.setString(command,forType:.string)
                 }
             }
             if let workspace = session.workspace, !workspace.isEmpty, workspace != "-" {
                 Button("切换到项目窗口") { Task { await board.focusProject(session) } }
             }
             Divider()
             Button("复制任务") {
                 NSPasteboard.general.clearContents()
                 NSPasteboard.general.setString(session.task ?? "",forType:.string)
             }
         }
    }
}

private struct Priority: View {
    let level: String
    var body: some View {
        Text(level).font(.system(size:10,weight:.bold,design:.rounded))
            .foregroundStyle(ink(level)).padding(.horizontal,6).padding(.vertical,2)
            .background(ink(level).opacity(0.12),in:RoundedRectangle(cornerRadius:5))
    }
}

private struct TodoTile: View {
    let todo: Todo
    @ObservedObject var board: Board
    @LocalState private var targeted = false
    @LocalState private var over = false
    var late: Bool { !todo.done && todo.due_state == "overdue" }
    var body: some View {
        HStack(spacing:9) {
            Button { Task { await board.toggle(todo) } } label: {
                Image(systemName:todo.done ? "checkmark.circle.fill" : "circle")
                    .font(.system(size:19,weight:.medium))
                    .foregroundStyle(todo.done ? mint : Color.secondary.opacity(0.55))
                    .frame(width:23,height:30).contentShape(Rectangle())
            }.buttonStyle(.plain).help(todo.done ? "恢复任务" : "完成任务")
            VStack(alignment:.leading,spacing:4) {
                Text(todo.title).font(.system(size:13,weight:.medium)).lineLimit(3)
                    .strikethrough(todo.done).foregroundStyle(todo.done ? .secondary : .primary)
                HStack(spacing:7) {
                    Priority(level:todo.priority)
                    if !todo.due_time.isEmpty {
                        Label(todo.due_time,systemImage:"clock").foregroundStyle(late ? Color.red : (todo.due_state == "soon" ? .orange : .secondary))
                    }
                    if todo.is_daily != 0 { Label("每日",systemImage:"repeat") }
                    if todo.pomo_count > 0 { Label("\(todo.pomo_count)",systemImage:"timer") }
                }.font(.system(size:10.5)).foregroundStyle(.secondary).labelStyle(CompactLabel())
            }.frame(maxWidth:.infinity,alignment:.leading).contentShape(Rectangle())
             .onTapGesture(count:2) { board.edit(todo) }
            if over {
                Glyph(icon:"pencil",tip:"编辑任务") { board.edit(todo) }
            }
            if !todo.done {
                Image(systemName:"line.3.horizontal").foregroundStyle(.tertiary)
                    .font(.system(size:12,weight:.medium)).frame(width:18,height:28)
                    .contentShape(Rectangle()).draggable(board.token + ":" + String(todo.id)) {
                        Text(todo.title).lineLimit(1).padding(8).background(.regularMaterial,in:Capsule())
                    }.help("拖到另一项的上半或下半部排序，或拖到上方的优先级")
            }
        }
        .modifier(Tile(accent:targeted ? coral : (late ? Color.red.opacity(0.42) : nil)))
        .onHover { over = $0 }
        .dropDestination(for:String.self) { items,point in
            !todo.done && board.drop(items,priority:todo.priority,before:todo.id,after:point.y > 28)
        } isTargeted: { targeted = $0 }
        .contextMenu {
            Button("编辑任务") { board.edit(todo) }
            Button(todo.done ? "恢复任务" : "标为完成") { Task { await board.toggle(todo) } }
            if !todo.done {
                Menu("优先级") {
                    ForEach(levels,id:\.self) { p in
                        Button(p) { Task { await board.move(todo.id,to:p) } }
                    }
                }
                Button("开始 25 分钟专注") {
                    board.focus = Focus(id:todo.id,end:Date().addingTimeInterval(1500))
                    board.layout()
                }.disabled(board.focus != nil)
            }
            Divider()
            Button("删除任务…",role:.destructive) {
                board.deleteTarget = todo
                board.setMode(.expanded)
            }.disabled(board.draft != nil)
        }
    }
}

private struct Editor: View {
    @ObservedObject var board: Board
    @Binding var draft: Draft
    @FocusState private var editing: Bool
    var body: some View {
        VStack(spacing:10) {
            TextField("任务名称", text:$draft.title)
                .textFieldStyle(.plain).font(.system(size:14))
                .focused($editing).onSubmit { Task { await board.save() } }
            Divider()
            HStack(spacing:8) {
                Picker("优先级",selection:$draft.priority) {
                    ForEach(levels,id:\.self) { Text($0).tag($0) }
                }.labelsHidden().frame(width:60)
                TextField("HH:mm", text:$draft.due).frame(width:61)
                    .help("可选，24 小时制，如 18:00")
                    .onSubmit { Task { await board.save() } }
                Toggle("每日",isOn:$draft.daily).toggleStyle(.checkbox)
                Spacer(minLength:0)
                Button("取消") { board.cancel() }.buttonStyle(.plain)
                Button(draft.original == nil ? "添加" : "保存") { Task { await board.save() } }
                    .buttonStyle(.borderedProminent).disabled(!draft.valid)
            }.controlSize(.small)
        }.padding(12)
        .background(.background,in:RoundedRectangle(cornerRadius:12))
        .overlay(RoundedRectangle(cornerRadius:12).strokeBorder(coral.opacity(0.65)))
        #if !TEST
        .onAppear { DispatchQueue.main.async { editing = true } }
        #endif
    }
}

private struct ProgressLine: View {
    @ObservedObject var board: Board
    @LocalState private var target: String?
    var body: some View {
        let total = board.state.todos.count
        let done = total - board.state.remaining
        HStack(spacing:8) {
            Text("今日完成").foregroundStyle(.secondary)
            Text("\(done)/\(total)").fontWeight(.semibold).monospacedDigit()
            GeometryReader { g in
                Capsule().fill(.primary.opacity(0.10)).overlay(alignment:.leading) {
                    Capsule().fill(LinearGradient(colors:[coral,gold],startPoint:.leading,endPoint:.trailing))
                        .frame(width:g.size.width * CGFloat(done) / CGFloat(max(1,total)))
                        .animation(.easeOut(duration:0.2),value:done)
                }
            }.frame(height:5).accessibilityHidden(true)
            ForEach(levels,id:\.self) { level in
                Priority(level:level).padding(.vertical,4)
                    .overlay(RoundedRectangle(cornerRadius:6).strokeBorder(target == level ? coral : .clear))
                    .dropDestination(for:String.self) { items,_ in
                        board.drop(items,priority:level)
                    } isTargeted: { target = $0 ? level : nil }
            }
        }.font(.system(size:11))
    }
}

struct BoardView: View {
    @ObservedObject var board: Board
    var body: some View {
        Group {
            if board.mode == .compact { Island(board:board) }
            else { expanded }
        }.frame(maxWidth:.infinity,maxHeight:.infinity).tint(coral)
    }
    private var expanded: some View {
        VStack(spacing:9) {
            Heading(board:board)
            if let text = board.message ?? (board.online == false ? "本机服务未连接，正在重试…" : board.notice) {
                Text(text).lineLimit(1).font(.system(size:12,weight:.medium)).foregroundStyle(coral)
            }
            if let f = board.focus {
                HStack {
                    Image(systemName:"timer").foregroundStyle(coral)
                    Text(board.state.todos.first { $0.id == f.id }?.title ?? "专注中").lineLimit(1)
                    Spacer()
                    ClockLabel(focus:f)
                    Glyph(icon:"stop.fill",tip:"结束专注") { board.focus = nil; board.layout() }
                }.font(.system(size:12,weight:.semibold))
            }
            if board.tab == .todos { ProgressLine(board:board) }
            if let d = board.draft {
                Editor(board:board,draft:Binding(get:{ board.draft ?? d }, set:{ if board.draft != nil { board.draft = $0 } }))
                    .disabled(board.saving)
            }
            if let target = board.deleteTarget {
                HStack {
                    Text("删除「\(target.title)」？").lineLimit(1).truncationMode(.middle)
                    Spacer()
                    Button("取消") { board.cancel() }
                    Button("删除",role:.destructive) { Task { await board.remove() } }
                }.controlSize(.small).disabled(board.saving)
            }
            content.frame(maxHeight:.infinity)
                .disabled(board.saving || board.draft != nil || board.deleteTarget != nil || board.online == false)
            if board.reportPrompt {
                VStack(alignment:.leading,spacing:6) {
                    Text("今天还没有日报").font(.system(size:12,weight:.semibold))
                    Text("生成时会将今天的会话片段和待办交给 Codex 处理。")
                        .font(.system(size:11)).foregroundStyle(.secondary)
                    HStack {
                        Button("打开目录") {
                            if !board.openDocument(board.reportDirectory) { board.hint("未能打开日报目录") }
                        }
                        Spacer()
                        Button("取消") { board.reportPrompt = false; board.layout() }
                        Button("生成并打开") { Task { await board.generateReport() } }
                            .buttonStyle(.borderedProminent)
                    }.controlSize(.small)
                }.padding(9).background(.primary.opacity(0.055),in:RoundedRectangle(cornerRadius:12))
            }
            Divider()
            HStack(spacing:8) {
                Button { board.edit() } label: {
                    Label("添加任务",systemImage:"plus").font(.system(size:12,weight:.semibold))
                        .padding(.horizontal,12).frame(height:28)
                        .foregroundStyle(.white).background(coral,in:Capsule())
                }.buttonStyle(.plain).help("添加任务  ⌘N").disabled(board.draft != nil || board.deleteTarget != nil || board.online == false || board.saving)
                Spacer()
                if board.saving { ProgressView().controlSize(.small) }
                MailSlot(board:board)
                Button { board.openReport() } label: {
                    HStack(spacing:4) {
                        if board.generating { ProgressView().controlSize(.small) }
                        else { Image(systemName:"doc.text") }
                        Text(board.generating ? "生成中" : "日报")
                    }.font(.system(size:12,weight:.medium))
                        .frame(width:66,height:29)
                        .background(.primary.opacity(0.065),in:Capsule()).contentShape(Rectangle())
                }.buttonStyle(.plain).disabled(board.generating).help("打开今日日报，或选择生成")
                Glyph(icon:board.enlarged ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right",
                      tip:board.enlarged ? "还原面板大小" : "放大面板",color:.primary) { board.toggleSize() }

            }
        }
        .padding(.horizontal,14).padding(.top,11).padding(.bottom,13)

    }

    @ViewBuilder private var content: some View {
        if (board.tab == .sessions ? board.state.sessions.isEmpty : board.state.todos.isEmpty) {
            VStack(spacing:9) {
                Image(systemName:board.tab == .sessions ? "bubble.left.and.bubble.right" : "checkmark.circle")
                    .font(.system(size:25)).foregroundStyle(coral)
                Text(board.online == nil ? "正在连接…" : (board.tab == .sessions ? "暂无会话" : "今天还没有待办"))
                    .font(.system(size:13,weight:.medium)).foregroundStyle(.secondary)
            }.frame(maxWidth:.infinity,maxHeight:.infinity)
        } else {
            ScrollView {
                LazyVStack(spacing:7) {
                    if board.tab == .sessions {
                        ForEach(board.state.sessions) { s in SessionTile(session:s,board:board) }
                    } else {
                        ForEach(board.rows) { t in TodoTile(todo:t,board:board) }
                    }
                }.padding(.vertical,1)
            }.scrollIndicators(.automatic).id(board.tab.rawValue + (board.tab == .sessions ? String(board.state.waiting) : ""))
        }
    }
}
