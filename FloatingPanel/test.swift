import SwiftUI
import AppKit

extension PanelApp {
    func runChecks() {
        Task { @MainActor in
            func pause() async { try? await Task.sleep(for:.milliseconds(360)) }
            func verify(_ ok: Bool, _ label:String) {
                guard ok else { print("FAIL",label); exit(1) }
                print("PASS",label)
            }
            @MainActor func capture(_ name:String) async {
                await pause()
                guard let path = ProcessInfo.processInfo.environment["CLAWD_TEST_PREVIEW"] else { return }
                let v = panel.contentView!
                v.layoutSubtreeIfNeeded()
                let rep = v.bitmapImageRepForCachingDisplay(in:v.bounds)!
                v.cacheDisplay(in:v.bounds,to:rep)
                try! rep.representation(using:.png, properties:[:])!.write(to:URL(fileURLWithPath:path+"-"+name+".png"))
            }
            // Send events only to the isolated test panel, without moving the user's cursor.
            @MainActor func mouse(_ type: NSEvent.EventType, at point: NSPoint) {
                let event = NSEvent.mouseEvent(with:type,location:point,modifierFlags:[],
                    timestamp:ProcessInfo.processInfo.systemUptime,windowNumber:panel.windowNumber,
                    context:nil,eventNumber:0,clickCount:type == .mouseMoved ? 0 : 1,pressure:0)!
                panel.sendEvent(event)
            }
            panel.orderFrontRegardless()
            await board.refresh()
            verify(board.online == true && board.state.running == 2 && board.state.unread == 1 && board.state.remaining == 4,"read state")
            verify(panel.frame.height == 38 && panel.level == .floating && !panel.hidesOnDeactivate,"island")
            guard let glass = panel.contentView as? NSGlassEffectView else { exit(1) }
            verify(glass.style == .regular && glass.contentView?.bounds.size == panel.frame.size,"system Liquid Glass")
            await capture("island")
            bridge.start()
            bridge.receive(["expanded":true,"unread":-1,"online":true],at:0)
            bridge.receive(["expanded":2,"unread":1,"online":"true"],at:0)
            verify(board.mail == nil, "invalid peer messages ignored")
            bridge.receive(["expanded":false,"unread":3,"online":true],at:1)
            verify(panel.frame.width == 284 && board.mail?.unread == 3,"shared slots")
            await capture("shared")
            mouse(.mouseMoved,at:NSPoint(x:panel.frame.width-30,y:19))
            await pause()
            verify(board.mode == .compact, "envelope hover stays compact")
            bridge.toggleMail()
            verify(bridge.events.last?.1["frame"] as? String == NSStringFromRect(panel.frame),"mail receives current anchor")
            verify(bridge.events.last?.1["action"] as? String == "show","request mail panel")
            bridge.receive(["expanded":true,"unread":3,"online":true],at:2)
            let center = NSPoint(x:100,y:19)
            mouse(.mouseMoved,at:center)
            await pause()
            verify(board.mode == .compact && bridge.events.last?.1["action"] as? String == "show","hover leaves mail open")
            mouse(.leftMouseDown,at:center)
            mouse(.leftMouseUp,at:center)
            await pause()
            verify(bridge.events.contains(where:{$0.1["action"] as? String == "hide"}),"switch back to Clawd")
            verify(board.mode == .expanded && panel.frame.width == 380,"click expands")
            bridge.receive(["expanded":false,"unread":3,"online":true],at:3)
            await capture("sessions")
            @MainActor func footer(_ trailing: CGFloat) async {
                let point = NSPoint(x:panel.frame.width-trailing,y:28)
                mouse(.leftMouseDown,at:point)
                mouse(.leftMouseUp,at:point)
                await pause()
            }
            await footer(26)
            verify(panel.frame.width == 540 && board.enlarged,"footer enlarges")
            await footer(26)
            verify(panel.frame.width == 380 && !board.enlarged,"footer restores")
            var openedFile: URL?
            board.openDocument = { openedFile = $0; return true }
            await footer(80)
            verify(board.reportPrompt && openedFile == nil,"missing report asks before generation")
            await capture("report")
            let file = board.todayReport
            board.generate = { _ in
                try? FileManager.default.createDirectory(at:file.deletingLastPathComponent(),withIntermediateDirectories:true)
                try? Data("test".utf8).write(to:file)
                return true
            }
            await board.generateReport()
            verify(openedFile == file && !board.reportPrompt && !board.generating,"generated report opens")
            openedFile = nil
            await pause()
            await footer(80)
            verify(openedFile == file && board.mode == .compact,"footer opens existing report")
            board.select(.sessions)
            await pause()
            await footer(149)
            verify(board.mode == .compact && bridge.events.last?.1["action"] as? String == "show","footer switches to Mail")
            bridge.receive(["expanded":true,"unread":3,"online":true],at:3)
            bridge.receive(["expanded":false,"unread":3,"online":true],at:4)
            board.select(.sessions)
            await pause()
            await footer(149)
            try? await Task.sleep(for:.milliseconds(2650))
            verify(board.mode == .expanded && board.message?.contains("邮箱未响应") == true,"no acknowledgement restores panel")
            board.message = nil
            let workerFile = CodexThreads.home.appendingPathComponent("rollout-test-00000000-0000-0000-0000-000000000004.jsonl")
            func append(_ obj: [String:Any], to url:URL) {
                let handle = try! FileHandle(forWritingTo:url)
                _ = try! handle.seekToEnd()
                try! handle.write(contentsOf:JSONSerialization.data(withJSONObject:obj) + Data([10]))
                try! handle.close()
            }
            append(["type":"event_msg","payload":["type":"task_started","turn_id":"turn4"]],to:workerFile)
            append(["type":"response_item","payload":["type":"function_call","name":"request_user_input_async","call_id":"call_test"]],to:workerFile)
            append(["type":"response_item","payload":["type":"function_call_output","call_id":"call_test"]],to:workerFile)
            board.select(.todos)
            fold()
            await board.refresh()
            verify(board.state.waiting == 1 && board.state.running == 2 && board.state.sessions.first?.waiting == true,"async prompt remains pinned beyond HUD list")
            verify(board.state.sessions.first?.target?.id?.hasSuffix("004") == true,"waiting card links to verified thread")
            await capture("waiting")
            let noticePoint = NSPoint(x:100,y:11)
            mouse(.leftMouseDown,at:noticePoint)
            mouse(.leftMouseUp,at:noticePoint)
            await pause()
            verify(board.tab == .sessions && board.mode == .expanded,"waiting count opens sessions")
            await capture("pending")
            func answer(_ id:String) {
                append(["type":"response_item","payload":["type":"message","role":"user","content":[["text":"<send_user_message_question_reply>\\n"+id]]]],to:workerFile)
            }
            answer("different")
            await board.refresh()
            verify(board.state.waiting == 1,"unrelated reply keeps request")
            answer("call_test")
            await board.refresh()
            verify(board.state.waiting == 0 && board.state.sessions.count == 3,"reply clears waiting")
            board.advanceNotice()
            let firstFile = CodexThreads.home.appendingPathComponent("rollout-test-00000000-0000-0000-0000-000000000001.jsonl")
            append(["type":"event_msg","payload":["type":"task_started","turn_id":"turn1"]],to:firstFile)
            append(["type":"response_item","payload":["type":"function_call","name":"request_user_input","call_id":"sync"]],to:firstFile)
            await board.refresh()
            verify(board.state.waiting == 1 && board.state.running == 1 && board.state.sessions.count == 3,"matching card is not duplicated or counted as running")
            append(["type":"response_item","payload":["type":"function_call_output","call_id":"sync"]],to:firstFile)
            await board.refresh()
            verify(board.state.waiting == 0 && board.state.running == 2,"sync answer restores running")
            board.advanceNotice()
            await pause()
            mouse(.mouseMoved,at:NSPoint(x:panel.frame.width+60,y:19))
            await pause()
            await pause()
            verify(board.mode == .expanded,"leaving keeps panel open")
            fold()
            await pause()
            mouse(.mouseMoved,at:center)
            await pause()
            verify(board.mode == .compact && panel.frame.height == 38,"hover stays compact after folding")
            board.select(.todos)
            verify(board.mode == .expanded && board.size.height <= 630,"explicit tab selection")
            await capture("todos")
            panel.appearance = NSAppearance(named:.aqua)
            await capture("light")
            board.edit()
            board.draft?.title = "Review 'macOS' & UI"
            board.draft?.due = "25:00"
            verify(board.draft?.valid == false,"reject invalid time")
            board.draft?.due = "17:30"
            board.draft?.daily = true
            await capture("editor")
            await board.save()
            guard let t = board.state.todos.first(where: { $0.title == "Review 'macOS' & UI" }) else { print("FAIL add");exit(1) }
            verify(t.is_daily == 1 && t.due_time == "17:30","add")
            board.edit(t)
            board.draft?.title = "中文 · 修改"
            await board.refresh()
            await board.save()
            verify(board.state.todos.first(where:{$0.id == t.id})?.title == "中文 · 修改","edit same id")
            verify(!board.drop(["external"],priority:"P2"),"foreign drop ignored")
            await board.move(t.id,to:"P0",before:1)
            verify(board.rows.first?.id == t.id && board.rows.first?.priority == "P0","move and reprioritize")
            await board.move(t.id,to:"P0",before:1,after:true)
            verify(board.rows[1].id == t.id, "move below")
            board.focus = Focus(id:t.id,end:Date().addingTimeInterval(-1))
            await board.tick()
            verify(board.rows.first(where:{$0.id == t.id})?.pomo_count == 1 && board.focus == nil,"focus timer")
            await board.toggle(t)
            verify(board.state.todos.first(where:{$0.id == t.id})?.done == true,"mark complete")
            board.deleteTarget = t
            await board.remove()
            verify(!board.state.todos.contains(where:{$0.id == t.id}),"delete")
            fold()
            var next = board.state
            next.sessions[0] = Session(id:next.sessions[0].id,status:"DONE",source:"codex",workspace:"Clawd Studio")
            board.apply(next)
            verify(board.notice != nil && panel.frame.height == 60 && panel.frame.width == 284,"completion retains slots")
            bridge.receive(["expanded":false,"unread":4,"online":true],at:5)
            verify(board.notice?.contains("专注完成") == true,"timer retains priority")
            board.advanceNotice()
            verify(board.notice?.contains("Clawd Studio") == true,"no notification overwrite")
            board.advanceNotice()
            verify(board.notice?.contains("Agent Mail") == true,"mail notification queued")
            await capture("notice")
            board.advanceNotice()
            board.edit()
            board.draft?.title = "temporary draft"
            bridge.receive(["expanded":true,"unread":4,"online":true],at:ProcessInfo.processInfo.systemUptime+3)
            verify(board.mode == .compact && board.draft?.title == "temporary draft","mail activation yields and retains draft")
            bridge.expire(at:ProcessInfo.processInfo.systemUptime+12)
            verify(board.mail == nil && panel.frame.width == 214,"recover single island")
            board.cancel()
            board.select(.sessions)
            await board.refresh()
            let running = board.state.sessions[0], agy = board.state.sessions[1], done = board.state.sessions[2]
            verify(running.project == done.project && running.link != done.link,"same project, distinct links")
            verify(running.link?.absoluteString == "codex://threads/00000000-0000-0000-0000-000000000001","Codex thread URL")
            verify(agy.link == nil,"never send agent UUIDs to the Gemini chat URL handler")
            let agentID = UUID(uuidString:agy.conversationID!)!
            let root = UUID(uuidString:"00000000-0000-0000-0000-000000000004")!
            let db = URL(fileURLWithPath:ProcessInfo.processInfo.environment["HOME"]!).appendingPathComponent("test.db")
            verify(Antigravity.rootID(agentID,database:db) == root,"resolve nested agent parents")
            let page = URL(string:"http://127.0.0.1:54500/c/\(root)?example=true")!
            verify(Antigravity.conversation(page,on:page) == root,"verify destination by UUID without query")
            let mismatch = URL(string:"http://127.0.0.1:54499/c/\(root)")!
            verify(Antigravity.conversation(mismatch,on:page) == nil,"reject unrelated local service")
            verify(Session(id:"codex:../other?x",status:"IDLE",source:"codex").link == nil,"reject malformed ID")
            let codex = CodexThreads()
            func worker(_ number: Int, _ cwd: String = "/work/missing") -> Session {
                var s = Session(id:"codex:00000000-0000-0000-0000-" + String(format:"%012x",number),
                                status:"DONE", source:"codex",workspacePath:cwd,createdAt:1099,lastEvent:"SessionEnd",unread:true,updatedAt:1106)
                s.target = codex.resolve(s)
                return s
            }
            let only = worker(11,"/work/only")
            let cli = worker(14)
            verify(cli.link == nil && cli.resumeCommand == "codex resume " + cli.conversationID!,"CLI history is not a desktop destination")
            verify(worker(15).link == nil,"do not open exec workers")
            verify(worker(8).target == .parent(running.conversationID!),"explicit spawn parent")
            verify(worker(7).target == .parent(only.target!.id!),"attached conversation parent")
            verify(worker(9).target == .unavailable,"parent cycle blocked")
            verify(worker(5).link == nil && worker(6).link == nil,"no links for missing files or archived threads")
            verify(worker(12,"/work/shared").target == .ambiguous,"no guessing between multiple conversations")
            verify(only.target == .project("00000000-0000-0000-0000-000000000004"),"labelled same-project fallback")
            var old = only
            old.createdAt = 5000
            old.updatedAt = 5010
            verify(codex.resolve(old) == .unavailable,"stale project rejected")
            var launched = false
            board.openConversation = { _ in launched = true; return true }
            let absent = worker(13)
            await board.jump(cli)
            verify(!launched && board.mode == .expanded,"CLI click stays in panel")
            await board.jump(absent)
            verify(!launched && absent.link == nil && absent.resumeCommand == nil && board.mode == .expanded,"missing thread never reaches macOS")
            await board.jump(old)
            verify(!launched,"recheck stale card before dispatch")
            board.openConversation = { _ in false }
            await board.jump(done)
            verify(board.mode == .expanded && board.state.unread == 1,"failed open keeps unread")
            var opened: URL?
            board.openConversation = { url in opened = url; return true }
            await board.jump(only)
            verify(opened == only.link && board.mode == .compact && board.state.unread == 1,"alternate opens saved target without clearing original unread")
            board.advanceNotice()
            board.select(.sessions)
            await board.jump(done)
            verify(opened == done.link && board.mode == .compact && board.state.unread == 0,"open selected thread then fold and mark read")
            board.select(.sessions)
            await capture("jump")
            opened = nil
            var agentOpened: UUID?
            board.openAgent = { id in agentOpened = id; return root }
            let secondRow = NSPoint(x:115, y:panel.frame.height-138)
            mouse(.leftMouseDown,at:secondRow)
            mouse(.leftMouseUp,at:secondRow)
            await pause()
            verify(agentOpened == agentID && opened == nil && board.mode == .compact,"click agent card without opening Gemini chat URL")
            board.advanceNotice()
            board.select(.sessions)
            board.openAgent = { _ in throw Antigravity.Failure.unconfirmed }
            var unread = agy
            unread.unread = true
            await board.jump(unread)
            verify(board.mode == .expanded && !board.saving && board.message == Antigravity.Failure.unconfirmed.rawValue,"unconfirmed jump keeps panel open")
            board.openAgent = { _ in throw Antigravity.Failure.permission }
            await board.jump(unread)
            verify(board.mode == .expanded && board.message == Antigravity.Failure.permission.rawValue,"permission required without false success")
            verify(agy.resumeCommand?.hasSuffix(" --conversation 00000000-0000-0000-0000-000000000002") == true,"CLI recovery uses the same ID")
            bridge.stop()
            verify(bridge.events.last?.1["visible"] as? Bool == false,"release on quit")
            exit(0)
        }
    }
}
