import AppKit
import SwiftUI
import ServiceManagement

let lavender = Color(red:0.84, green:0.75, blue:1)
let sea = Color(red:0.55, green:0.90, blue:0.79)
let ink = Color(red:0.12, green:0.085, blue:0.18)

struct LoginSwitch: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button { configuration.isOn.toggle() } label: {
            Capsule().fill(configuration.isOn ? sea : Color.gray.opacity(0.6))
                .frame(width:40, height:23)
                .overlay(alignment:configuration.isOn ? .trailing : .leading) {
                    Circle().fill(.white).shadow(radius:1).frame(width:19,height:19).padding(2)
                }
        }.buttonStyle(.plain)
        .accessibilityRepresentation { Toggle(isOn:configuration.$isOn) { configuration.label } }
    }
}

struct Panel: View {
    @ObservedObject var bridge: Bridge
    var status: Color { bridge.ready && bridge.desktop ? sea : bridge.active || bridge.waiting ? .orange : lavender }
    func endpoint(_ title: String, _ subtitle: String, _ icon: String, _ hue: Color) -> some View {
        VStack(spacing:6) {
            Image(systemName:icon).font(.system(size:22,weight:.medium)).foregroundStyle(hue)
                .frame(width:46,height:41).background(hue.opacity(0.13),in:RoundedRectangle(cornerRadius:12))
            Text(title).font(.system(size:15,weight:.semibold))
            Text(subtitle).font(.system(size:12)).foregroundStyle(.secondary)
        }.frame(width:104)
    }
    var body: some View {
        VStack(alignment:.leading,spacing:14) {
            HStack {
                Text("T32X").font(.system(size:23,weight:.bold,design:.rounded))
                Spacer()
                Label(bridge.title,systemImage:bridge.ready ? "checkmark.circle.fill" : "circle.dotted")
                    .font(.system(size:12,weight:.semibold)).foregroundStyle(status)
                    .padding(.vertical,5).padding(.horizontal,10).background(status.opacity(0.1),in:Capsule())
            }
            VStack(spacing:13) {
                HStack(spacing:0) {
                    endpoint("T3 Code",bridge.counts != nil ? "Connected" : bridge.ready ? "Waiting for T3" : "Offline",
                             "terminal",lavender)
                    VStack(spacing:8) {
                        Image(systemName:"arrow.left.arrow.right").font(.system(size:21,weight:.semibold))
                            .foregroundStyle(bridge.counts == nil ? Color.secondary : sea)
                        Text("This Mac").font(.caption).foregroundStyle(.secondary)
                    }.frame(maxWidth:.infinity)
                    endpoint("Codex",bridge.desktop ? "Open" : "Closed","bubble.left.and.text.bubble.right",sea)
                }
                Divider()
                HStack {
                    if let count = bridge.counts {
                        Label("\(count.groups) projects",systemImage:"folder")
                        Spacer()
                        Label("\(count.rows) chats",systemImage:"bubble.left.and.bubble.right")
                    } else {
                        Text(bridge.first ? "Pair this Mac to get started" : bridge.waiting ? "Retrying automatically" :
                             bridge.ready ? "Open T32X in T3 Code" : "Your chats stay in Codex")
                            .foregroundStyle(.secondary)
                    }
                }.font(.system(size:13,weight:.medium)).monospacedDigit().frame(height:17)
            }.padding(15).background(.white.opacity(0.052),in:RoundedRectangle(cornerRadius:15))
                .overlay(RoundedRectangle(cornerRadius:15).strokeBorder(.white.opacity(0.08)))
            Button {
                if bridge.active || bridge.waiting { bridge.stop() }
                else if bridge.first {
                    let ask = NSAlert()
                    ask.messageText = "Share your Codex projects with T3 on this Mac?"
                    ask.informativeText = "T3 will see eligible chats and can send messages with each chat’s existing Codex permissions. Full access can run commands, edit files and use the network without asking. Only pair your own trusted Mac."
                    ask.addButton(withTitle:"Connect T3")
                    ask.addButton(withTitle:"Cancel")
                    if ask.runModal() == .alertFirstButtonReturn { bridge.start() }
                } else { bridge.start() }
            } label: {
                let on = bridge.active || bridge.waiting
                Label(bridge.stopping ? "Stopping…" : bridge.busy ? "Sending a message…" : on ? "Stop T32X" :
                      bridge.first ? "Connect T3" : "Start T32X", systemImage:on ? "stop.fill" : "play.fill")
                    .font(.system(size:14,weight:.semibold)).frame(maxWidth:.infinity,minHeight:39)
                    .foregroundStyle(ink).background(lavender,in:RoundedRectangle(cornerRadius:11))
            }.buttonStyle(.plain).disabled(bridge.updating || bridge.stopping || bridge.busy)
            HStack {
                VStack(alignment:.leading,spacing:3) {
                    Text("Open at Login").fontWeight(.semibold)
                    Text("Starts T32X and opens Codex.").font(.system(size:12)).foregroundStyle(.secondary)
                }
                Spacer()
                if bridge.approval {
                    Button("Allow…") { SMAppService.openSystemSettingsLoginItems() }
                } else {
                    Toggle("Open at Login",isOn:Binding(get:{ bridge.login }, set:bridge.setLogin))
                        .toggleStyle(LoginSwitch()).disabled(bridge.first)
                }
            }
            if !bridge.problem.isEmpty {
                Button(bridge.problem) { bridge.showLog() }.foregroundStyle(.orange)
                    .font(.caption).buttonStyle(.plain).lineLimit(2).frame(maxWidth:.infinity,alignment:.leading)
            }
            Divider()
            HStack {
                Button(action:bridge.update) { Label(bridge.action,systemImage:"arrow.triangle.2.circlepath") }
                    .foregroundStyle(lavender).disabled(bridge.updating || bridge.stopping || bridge.busy)
                Spacer()
                Text(version).foregroundStyle(.secondary)
                Button("Quit") { NSApp.terminate(nil) }.disabled(bridge.updating).keyboardShortcut("q")
            }.font(.system(size:12,weight:.medium)).buttonStyle(.plain)
        }
        .padding(18).frame(width:348)
        .background(LinearGradient(colors:[Color(red:0.15,green:0.12,blue:0.20),Color(red:0.071,green:0.067,blue:0.102)],startPoint:.topTrailing,endPoint:.bottomLeading))
        .preferredColorScheme(.dark)
    }
}

@main @MainActor
final class Controller: NSObject, NSApplicationDelegate {
    static var owner: Controller!
    let pop = NSPopover()
    let bridge = Bridge()
    var item: NSStatusItem!
    var clock: Timer?
    static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let args = CommandLine.arguments
        if args.count == 2 && args[1] == "--login-status" {
            print(service.status == .enabled ? "enabled" : service.status == .requiresApproval ? "approval" : "off")
            return
        }
        if args.count == 3 && args[1] == "--render-demo" {
            let model = Bridge()
            model.ready = true
            model.active = true
            model.desktop = true
            model.login = true
            model.title = "Connected"
            model.counts = Counts(pid:0, groups:6, rows:28)
            let renderer = ImageRenderer(content:Panel(bridge:model).environment(\.colorScheme,.dark))
            renderer.scale = 2
            guard let image = renderer.cgImage,
                  let data = NSBitmapImageRep(cgImage:image).representation(using:.png,properties:[:]) else { exit(1) }
            do { try data.write(to:URL(fileURLWithPath:args[2]),options:.withoutOverwriting) }
            catch { exit(1) }
            return
        }
        owner = Controller()
        app.delegate = owner
        app.run()
    }
    func applicationDidFinishLaunching(_ notification: Notification) {
        item = NSStatusBar.system.statusItem(withLength:NSStatusItem.variableLength)
        item.button?.target = self
        item.button?.action = #selector(toggle)
        pop.behavior = .transient
        pop.appearance = NSAppearance(named:.darkAqua)
        pop.contentViewController = NSHostingController(rootView:Panel(bridge:bridge))
        bridge.statusChanged = { [weak self] state in self?.icon(state) }
        bridge.launch()
        if CommandLine.arguments.contains("--enable-login") && !bridge.first && !bridge.login && !bridge.approval {
            bridge.setLogin(true)
        }
        icon(bridge.title)
        clock = Timer.scheduledTimer(withTimeInterval:1,repeats:true) { [weak self] _ in
            Task { @MainActor in self?.bridge.tick() }
        }
        clock?.tolerance = 0.25
        if bridge.first { toggle() }
    }
    func icon(_ title: String) {
        guard let button = item.button, button.toolTip != "T32X · " + title else { return }
        let symbol = bridge.ready ? "arrow.left.arrow.right.circle.fill" :
            bridge.active ? "arrow.triangle.2.circlepath" : "pause.circle"
        button.image = NSImage(systemSymbolName:symbol, accessibilityDescription:"T32X")
        button.toolTip = "T32X · " + title
        button.setAccessibilityLabel("T32X · " + title)
    }
    @objc func toggle() {
        if pop.isShown { pop.performClose(nil); return }
        guard let button = item.button else { return }
        bridge.loginState()
        bridge.tick()
        pop.show(relativeTo:button.bounds,of:button,preferredEdge:.minY)
    }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool) -> Bool {
        if !pop.isShown { toggle() }
        return true
    }
    func applicationShouldTerminate(_ sender:NSApplication) -> NSApplication.TerminateReply {
        if bridge.updating { return .terminateCancel }
        if bridge.child?.isRunning != true { return .terminateNow }
        bridge.exiting = true
        bridge.stop()
        return .terminateLater
    }
}
