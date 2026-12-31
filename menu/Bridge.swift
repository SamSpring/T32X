import AppKit
import ServiceManagement
import SwiftUI

let support = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Library/Application Support/T32X")
let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "dev"
let service = SMAppService.mainApp

struct BridgeStatus: Decodable {
    let pid: Int32
    let clients: Int
    let busy, pairing: Bool
}
struct Counts: Decodable {
    let pid: Int32
    let groups, rows: Int
}

@MainActor
final class Bridge: ObservableObject {
    @Published var title = "Stopped"
    @Published var active = false
    @Published var ready = false
    @Published var busy = false
    @Published var counts: Counts?
    @Published var login = false
    @Published var approval = false
    @Published var problem = ""
    @Published var action = "Check for Updates"
    @Published var updating = false
    @Published var first = false
    @Published var waiting = false
    @Published var stopping = false
    @Published var desktop = false
    var child: Process?
    var next: [String] = []
    var retry: Date?
    var deadline: Date?
    var stopTime: Date?
    var exiting = false
    var stopped: (() -> Void)?
    var statusChanged: ((String) -> Void)?
    private var root = support
    private var data = support.appendingPathComponent("data")
    private var external = false
    private var log = support.appendingPathComponent("last-run.log")
    var setup = false
    let env = ["PATH":"/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
               "HOME":NSHomeDirectory(), "USER":NSUserName(), "LANG":"en_US.UTF-8",
               "TMPDIR":NSTemporaryDirectory(), "LOGNAME":NSUserName()]
    func launch() {
        let path = support.appendingPathComponent("bridge.path")
        if FileManager.default.fileExists(atPath:path.path) {
            guard let value = try? String(contentsOf:path, encoding:.utf8),
                  value.hasPrefix("/") else { problem = "Check the bridge folder."; return }
            root = URL(fileURLWithPath:value.trimmingCharacters(in:.newlines))
            data = root.appendingPathComponent(".private")
            external = true
        }
        first = !external && !FileManager.default.fileExists(atPath:data.appendingPathComponent("library.json").path)
        loginState()
        if !first { deadline = Date().addingTimeInterval(150); start() }
    }
    func loginState() {
        let value = service.status
        login = value == .enabled
        approval = value == .requiresApproval
    }
    func setLogin(_ value: Bool) {
        do {
            if value { try service.register() } else { try service.unregister() }
            problem = ""
        } catch { problem = "Check T32X in System Settings → Login Items." }
        loginState()
    }
    func start() {
        guard child == nil, !updating else { return }
        retry = nil
        problem = ""
        let executable = root.appendingPathComponent(external ? "bin/t32x" : "current/bin/t32x")
        guard FileManager.default.isExecutableFile(atPath:executable.path) else {
            if external {
                waiting = true
                retry = Date().addingTimeInterval(6)
                title = "Waiting for drive"
            } else { problem = "Run the source installer again." }
            return
        }
        waiting = false
        let p = Process()
        p.executableURL = executable
        p.arguments = [first ? "pair-desktop" : "open-codex"]
        p.environment = env
        p.currentDirectoryURL = root
        p.standardInput = FileHandle.nullDevice
        do {
            try Data().write(to:log,options:.atomic)
            let file = try FileHandle(forWritingTo:log)
            p.standardError = file
            p.standardOutput = file
            p.terminationHandler = { [weak self] proc in
                DispatchQueue.main.async { self?.ended(proc) }
            }
            try p.run()
            try? file.close()
            child = p
            active = true
            title = first ? "Pairing" : "Starting"
        } catch { problem = "Couldn’t start the bridge. Check the installation." }
    }
    func stop() {
        retry = nil
        deadline = nil
        waiting = false
        guard let p = child, p.isRunning else { title = "Stopped"; return }
        guard !stopping else { return }
        stopping = true
        title = "Stopping"
        stopTime = Date()
        // Ask our own foreground service to check its gate and shut down.
        // Never signal another bridge, T3 or the desktop.
        p.terminate()
    }
    func ended(_ proc: Process) {
        guard child === proc else { return }
        let clean = stopping && proc.terminationStatus == 0
        child = nil
        busy = false
        active = false
        stopping = false
        ready = false
        counts = nil
        title = "Stopped"
        if !clean {
            stopped = nil
            if !exiting, let deadline, deadline > Date() {
                waiting = true
                title = "Reconnecting"
                retry = Date().addingTimeInterval(8)
            } else {
                problem = "Check Codex and the startup log before retrying."
            }
        }
        if exiting { NSApp.reply(toApplicationShouldTerminate:true); return }
        let done = stopped
        stopped = nil
        done?()
    }
    func tick() {
        defer { statusChanged?(title) }
        if let retry, retry <= Date() { start() }
        let hasDesktop = !NSRunningApplication.runningApplications(withBundleIdentifier:"com.openai.codex").isEmpty
        if desktop != hasDesktop { desktop = hasDesktop }
        guard let p = child, p.isRunning else { return }
        if stopping {
            if let stopTime, Date().timeIntervalSince(stopTime) > 12 {
                stopping = false
                stopped = nil
                problem = "Still working. Wait for the reply before stopping."
                if exiting { exiting = false; NSApp.reply(toApplicationShouldTerminate:false) }
            }
            return
        }
        let path = data.appendingPathComponent("menu.json")
        guard let bytes = try? Data(contentsOf:path),
              let status = try? JSONDecoder().decode(BridgeStatus.self, from:bytes),
              status.pid == p.processIdentifier,
              let modified = try? path.resourceValues(forKeys:[.contentModificationDateKey]).contentModificationDate,
              abs(modified.timeIntervalSinceNow) < 28 else {
            if ready { ready = false; title = "Checking"; counts = nil }
            return
        }
        busy = status.busy
        ready = !status.pairing
        if ready { deadline = nil; first = false }
        title = status.pairing ? "Pairing" : busy ? "Sending" : !desktop ? "Open Codex" :
            status.clients > 0 ? "Connected" : "Listening"
        if status.clients > 0,
           let bytes = try? Data(contentsOf:data.appendingPathComponent("library-sidebar.json")),
           let value = try? JSONDecoder().decode(Counts.self, from:bytes),
           value.pid == p.processIdentifier { counts = value } else { counts = nil }
    }
    func showLog() { NSWorkspace.shared.activateFileViewerSelecting([log]) }
    func update() {
        guard !updating, !stopping, !busy else { return }
        if next.isEmpty {
            perform(["check",version])
        } else {
            let ask = NSAlert()
            ask.messageText = "Install T32X \(next[0])?"
            ask.informativeText = "Build source from SamSpring/T32X on GitHub (\(next[1].prefix(10))) and restart T32X. Both desktop apps stay open." + (external ? " This updates the menu only. Your external bridge stays in place." : "")
            ask.addButton(withTitle:"Install & Restart")
            ask.addButton(withTitle:"Cancel")
            guard ask.runModal() == .alertFirstButtonReturn else { return }
            if child != nil {
                stopped = { [weak self] in self?.install() }
                stop()
            } else { install() }
        }
    }
    func install() { perform(["install",version] + next) }
    func perform(_ args: [String]) {
        let p = Process(), output = Pipe()
        p.executableURL = URL(fileURLWithPath:"/bin/bash")
        p.arguments = [Bundle.main.url(forResource:"update",withExtension:"sh")!.path] + args
        p.environment = env
        p.standardOutput = output
        p.standardInput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        let install = args[0] == "install"
        action = install ? "Building update…" : "Checking…"
        updating = true
        p.terminationHandler = { proc in
            let result = String(decoding:output.fileHandleForReading.readDataToEndOfFile(),as:UTF8.self)
            DispatchQueue.main.async {
                self.updating = false
                self.next = []
                self.action = "Check for Updates"
                guard proc.terminationStatus == 0 else {
                    self.action = install ? "Install failed · Retry" : "Check failed · Retry"
                    return
                }
                if install {
                    let relaunch = Process()
                    relaunch.executableURL = URL(fileURLWithPath:"/usr/bin/open")
                    relaunch.arguments = ["-gn",Bundle.main.bundlePath]
                    do { try relaunch.run(); NSApp.terminate(nil) }
                    catch { self.problem = "Reopen T32X from Applications." }
                } else {
                    let fields = result.split(whereSeparator:\.isWhitespace).map(String.init)
                    if fields.count == 2 {
                        self.next = fields
                        self.action = "Install \(fields[0])"
                    } else { self.action = "Up to date · Check again" }
                }
            }
        }
        do { try p.run() } catch { updating = false; action = "Retry Update" }
    }
}
