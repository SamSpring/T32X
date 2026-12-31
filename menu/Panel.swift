import AppKit
import SwiftUI
import ServiceManagement

let lavender = Color(red:0.84, green:0.75, blue:1)
let sea = Color(red:0.55, green:0.90, blue:0.79)
let ink = Color(red:0.12, green:0.085, blue:0.18)
let brandBackground = Color(red:18.0/255, green:17.0/255, blue:26.0/255)

@MainActor enum Brand {
    static let wordmark = image("wordmark","svg")
    static let statusIcon: NSImage = {
        let icon = image("T32XTemplate","pdf")
        icon.isTemplate = true
        icon.size = NSSize(width:18,height:18)
        return icon
    }()
    private static func image(_ name:String, _ ext:String) -> NSImage {
        guard let url = Bundle.main.url(forResource:name,withExtension:ext),
              let result = NSImage(contentsOf:url), result.isValid else {
            fatalError("Missing T32X artwork: \(name)")
        }
        return result
    }
    static func check() {
        let appIcon = image("AppIcon","icns")
        precondition(appIcon.representations.contains { $0.pixelsWide == 1024 })
        precondition(Bundle.main.object(forInfoDictionaryKey:"CFBundleIconFile") as? String == "AppIcon.icns")
        precondition(wordmark.size.width > 3 * wordmark.size.height)
        precondition(statusIcon.isTemplate && statusIcon.size == NSSize(width:18,height:18))
        print("Verified horizontal logo, square app icon and 18 pt menu bar template")
    }
}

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
                Image(nsImage:Brand.wordmark).resizable().scaledToFit()
                    .frame(width:114,height:35,alignment:.leading)
                    .accessibilityLabel("T32X")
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
                    if !bridge.problem.isEmpty {
                        Button(bridge.problem) { bridge.showLog() }.foregroundStyle(.orange)
                            .font(.system(size:12,weight:.medium)).buttonStyle(.plain)
                    } else if let count = bridge.counts {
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
        .background(LinearGradient(stops:[
            .init(color:brandBackground, location:0.14),
            .init(color:Color(red:0.15,green:0.12,blue:0.20), location:0.55),
            .init(color:brandBackground, location:1)
        ],startPoint:.top,endPoint:.bottom))
        .preferredColorScheme(.dark)
    }
}

// NSStatusItem coordinates and visibleFrame both use AppKit screen points.
// A second display can have either coordinate negative. Do not assume (0, 0).
struct MenuPlacement {
    static func safeArea(_ screen: NSScreen) -> NSRect {
        let frame = screen.frame
        var safe = screen.visibleFrame.intersection(frame).insetBy(dx:8, dy:5)
        let bar = max(NSStatusBar.system.thickness, screen.safeAreaInsets.top)
        safe.size.height = min(safe.maxY,frame.maxY-bar-5) - safe.minY
        return safe
    }
    static func fit(_ frame: NSRect, in safe: NSRect) -> NSRect {
        var rect = frame
        rect.origin.x = max(safe.minX,min(frame.minX,safe.maxX-frame.width))
        rect.origin.y = max(safe.minY,min(frame.minY,safe.maxY-frame.height))
        return rect
    }
    @MainActor static func measure(_ bridge: Bridge) -> (NSHostingController<Panel>, NSSize) {
        let host = NSHostingController(rootView:Panel(bridge:bridge))
        let measured = host.view.fittingSize
        let size = NSSize(width:ceil(measured.width), height:ceil(measured.height))
        host.sizingOptions = []
        host.view.setFrameSize(size)
        return (host,size)
    }
    @MainActor static func check() {
        Brand.check()
        var sizes: [NSSize] = []
        for state in 0..<7 {
            let model = Bridge()
            switch state {
            case 0: model.first = true
            case 1: model.problem = "Startup failed · Show log"
            case 2: model.approval = true
            case 3: model.title = "Waiting for drive"; model.waiting = true
            case 4: model.busy = true; model.active = true
            case 5: model.action = "Up to date · Check again"; model.counts = Counts(pid:0, groups:80, rows:345)
            default: break
            }
            sizes.append(measure(model).1)
        }
        guard let size = sizes.first, sizes.allSatisfy({ $0 == size }),
              size.width == 348, size.height < 435 else {
            print("Unexpected sizes",sizes)
            exit(1)
        }
        var tests = 0
        let areas = NSScreen.screens.map { safeArea($0) } + [
            NSRect(x:-1432,y:64,width:1424,height:808),
            NSRect(x:20,y:-720,width:1004,height:696),
            NSRect(x:1448,y:5,width:1180,height:560)
        ]
        for safe in areas {
            for x in [safe.minX, safe.midX, safe.maxX] {
                for y in [safe.minY-40,safe.maxY-200,safe.maxY-420] {
                    let desired = NSRect(x:x-185,y:y,width:size.width+24,height:size.height+24)
                    precondition(safe.contains(fit(desired,in:safe)))
                    tests += 1
                }
            }
        }
        print("Checked",sizes.count,"menu states at",size,"and",tests,"positions across",NSScreen.screens.count,"connected displays and three test rectangles")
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
        if args.count == 2 && args[1] == "--check-layout" {
            MenuPlacement.check()
            return
        }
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
        pop.animates = false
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
        let verify = CommandLine.arguments.contains("--verify-menu")
        if bridge.first || verify { showMenu(checkInstallation:verify && !bridge.first) }
    }
    func icon(_ title: String) {
        guard let button = item.button, button.toolTip != "T32X · " + title else { return }
        button.image = Brand.statusIcon
        button.appearsDisabled = !bridge.active && !bridge.waiting
        button.toolTip = "T32X · " + title
        button.setAccessibilityLabel("T32X · " + title)
    }
    func fitShownMenu(_ host: NSHostingController<Panel>, on screen: NSScreen, measured: NSSize, record: Bool) {
        guard pop.isShown, pop.contentViewController === host, let window = host.view.window else { return }
        let safe = MenuPlacement.safeArea(screen)
        let placed = MenuPlacement.fit(window.frame, in:safe)
        if placed.origin != window.frame.origin { window.setFrameOrigin(placed.origin) }
        host.view.layoutSubtreeIfNeeded()
        guard record, CommandLine.arguments.contains("--verify-menu") else { return }
        let content = window.convertToScreen(host.view.convert(host.view.bounds, to:nil))
        let report: [String:Any] = [
            "version":Bundle.main.object(forInfoDictionaryKey:"CFBundleShortVersionString") as? String ?? "dev", "process":ProcessInfo.processInfo.processIdentifier,
            "screen":NSStringFromRect(screen.frame),"usable":NSStringFromRect(safe),
            "popover":NSStringFromRect(window.frame),"content":NSStringFromRect(content),
            "template":item.button?.image === Brand.statusIcon && Brand.statusIcon.isTemplate,
            "iconSize":NSStringFromSize(Brand.statusIcon.size),
            "menuButton":NSStringFromRect(item.button?.window?.frame ?? .zero),
            "fits":safe.contains(window.frame) && window.frame.contains(content)
                    && content.width >= measured.width && content.height >= measured.height
        ]
        if let bytes = try? JSONSerialization.data(withJSONObject:report, options:.sortedKeys) {
            try? bytes.write(to:support.appendingPathComponent("menu-verification.json"), options:.atomic)
        }
    }
    @objc func toggle() {
        if pop.isShown { pop.performClose(nil); return }
        showMenu(checkInstallation:false)
    }
    func showMenu(checkInstallation:Bool) {
        guard let button = item.button, let screen = button.window?.screen ?? NSScreen.main else { return }
        bridge.loginState()
        bridge.tick()
        // Measure before AppKit chooses an anchor. Otherwise the first SwiftUI
        // layout can grow an already positioned popover past the screen edge.
        let (host, size) = MenuPlacement.measure(bridge)
        pop.contentViewController = host
        pop.contentSize = size
        pop.show(relativeTo:button.bounds,of:button,preferredEdge:.minY)
        host.view.window?.makeKey()
        fitShownMenu(host,on:screen,measured:size,record:false)
        DispatchQueue.main.asyncAfter(deadline:.now()+0.25) { [weak self,weak host] in
            if let host { self?.fitShownMenu(host,on:screen,measured:size,record:true) }
        }
        if checkInstallation {
            // End the install check without sending any keys to a focused control.
            DispatchQueue.main.asyncAfter(deadline:.now()+60) { [weak self,weak host] in
                guard let self, let host, self.pop.contentViewController === host else { return }
                self.pop.performClose(nil)
            }
        }
    }
    func applicationDidChangeScreenParameters(_ note: Notification) {
        if pop.isShown { pop.performClose(nil) }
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
