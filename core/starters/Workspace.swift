import SwiftUI

@main
struct Workspace: App {
    @AppStorage("workspace.note") private var note = ""
    var body: some Scene {
        WindowGroup("Scratchpad") {
            VStack(alignment: .leading) {
                Text("Scratchpad").font(.title.bold())
                TextEditor(text: $note).accessibilityLabel("Note")
                Text("\(note.count) characters").foregroundStyle(.secondary)
            }.padding().frame(minWidth: 360, minHeight: 260)
        }.commands {
            CommandMenu("Notes") {
                Button("Copy Note") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(note, forType: .string)
                }.keyboardShortcut("c", modifiers: [.command, .shift])
            }
        }
    }
}
