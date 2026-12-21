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
            panel.orderFrontRegardless()
            await board.refresh()
            verify(board.online == true && board.state.running == 2 && board.state.unread == 1 && board.state.remaining == 4,"read state")
            verify(panel.frame.height == 38 && panel.level == .floating && !panel.hidesOnDeactivate,"island")
            await capture("island")
            let center = NSPoint(x:panel.frame.midX, y:panel.frame.midY)
            track(center,now:0); track(center,now:0.5)
            verify(board.mode == .peek && panel.frame.width == 380,"hover")
            await capture("sessions")
            let away = NSPoint(x:panel.frame.maxX+60,y:panel.frame.midY)
            track(away,now:1); track(away,now:2)
            verify(board.mode == .compact,"leave")
            board.select(.todos)
            track(away,now:3)
            verify(board.mode == .pinned && board.size.height <= 630,"pin")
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
            next.sessions[0] = Session(id:"0",status:"DONE",source:"codex",workspace:"Clawd Studio")
            board.apply(next)
            verify(board.notice != nil && panel.frame.width == 280,"completion pulse")
            await capture("notice")
            exit(0)
        }
    }
}
