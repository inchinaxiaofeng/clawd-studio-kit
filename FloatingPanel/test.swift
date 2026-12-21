import AppKit
import WebKit

extension PanelApp {
    func runChecks() {
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 1_200_000_000)
            @MainActor func check(_ test: String, _ action: String = "") async throws {
                if !action.isEmpty { _ = try await web.evaluateJavaScript(action + ";true") }
                try await Task.sleep(nanoseconds: 300_000_000)
                let pass = try await web.evaluateJavaScript(test) as? Bool
                print(test, pass == true, "frame", panel.frame.size, "visible content", !web.isHidden)
                guard pass == true && !web.isHidden else { exit(1) }
            }
            do {
                try await check("document.querySelector('#t-sess').innerText === '会话 1'")
                precondition(panel.level == .floating && !panel.hidesOnDeactivate)
                try await check("tab === 'todos' && document.querySelectorAll('#todo-list .card').length === 7",
                                "document.querySelector('#t-todo').click()")
                let size = panel.frame.size
                precondition(size.height > 400 && size.height <= 680)
                try await check("document.querySelector('#todo-list').clientHeight >= document.querySelector('#todo-list').scrollHeight || screen.availHeight < 640")
                let image = try await web.takeSnapshot(configuration: nil)
                if let path = ProcessInfo.processInfo.environment["CLAWD_TEST_PREVIEW"] {
                    let rep = NSBitmapImageRep(data: image.tiffRepresentation!)!
                    try rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: path))
                }
                try await check("document.querySelector('.shell').classList.contains('folded')", "document.querySelector('#fold').click()")
                precondition(panel.frame.height < 60)
                try await check("tab === 'todos'", "document.querySelector('#fold').click()")
                precondition(panel.frame.size == size)
                try await check("!document.querySelector('form').hidden", "document.querySelector('#add').click()")
                try await check("state.todos.length === 8 && document.querySelector('form').hidden",
                    "document.querySelector('#inp-title').value='demo';document.querySelector('form').requestSubmit()")
                try await check("state.todos[0].status === 'done'", "document.querySelector('#todo-list .card').click()")
                try await check("document.querySelectorAll('.actions button').length === 2 && !document.querySelector('[onclick*=recap]')")
                print("OK")
                exit(0)
            } catch { print(error); exit(1) }
        }
    }
}
