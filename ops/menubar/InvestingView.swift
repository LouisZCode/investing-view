// Investing View menu bar app (OPS-001, macOS). Build + install: sh ops/install_app.sh
//
// The server runs only while this app runs:
//   launch (Spotlight / Applications / login)  -> starts `python3 -u server.py`, opens the chart in the browser
//   menu bar icon -> Open Investing View | status | Restart Server | Open Log | Quit (stops the server)
// A server started by hand (Terminal) is used as it is and never stopped by the app.
//
// Why a compiled app and not a script / LaunchAgent: macOS privacy (TCC) blocks background programs from
// reading ~/Desktop, where the repo lives. A real app bundle gets a one-time "access the Desktop folder?"
// prompt, and the python it starts inherits that permission (no Full Disk Access needed).
//
// Paths are not compiled in: ops/install_app.sh writes Contents/Resources/config.json {repo, python, port}.

import Cocoa

struct Config: Decodable { let repo: String; let python: String; let port: Int }

enum Probe { case investingView, sick(String), other, nothing }   // sick = runs, but can't read its files or database

final class AppDelegate: NSObject, NSApplicationDelegate {
    var cfg: Config!
    var item: NSStatusItem!
    let statusLine = NSMenuItem(title: "Starting…", action: nil, keyEquivalent: "")
    let restartItem = NSMenuItem(title: "Restart Server", action: #selector(restart), keyEquivalent: "r")
    var server: Process?            // only set when this app started the server
    var external = false            // a server we didn't start answers on the port
    var stopping = false
    var waiting: Timer?
    var sickCount = 0, lastHeal = Date.distantPast    // sick 3 times in a row -> restart it, at most once per hour
    let logPath = NSString(string: "~/Library/Logs/investingview.log").expandingTildeInPath
    var url: URL { URL(string: "http://localhost:\(cfg.port)")! }

    func applicationDidFinishLaunching(_ n: Notification) {
        let path = Bundle.main.bundlePath + "/Contents/Resources/config.json"
        guard let data = FileManager.default.contents(atPath: path),
              let c = try? JSONDecoder().decode(Config.self, from: data) else {
            alert("Missing config", "Re-run: sh ops/install_app.sh (in the investingview repo).")
            NSApp.terminate(nil); return
        }
        cfg = c

        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        let img = NSImage(systemSymbolName: "chart.line.uptrend.xyaxis", accessibilityDescription: "Investing View")
        img?.isTemplate = true
        item.button?.image = img
        item.button?.toolTip = "Investing View"

        let menu = NSMenu()
        menu.autoenablesItems = false
        menu.addItem(withTitle: "Open Investing View", action: #selector(openChart), keyEquivalent: "o")
        statusLine.isEnabled = false
        menu.addItem(statusLine)
        menu.addItem(.separator())
        menu.addItem(restartItem)
        menu.addItem(withTitle: "Open Log", action: #selector(openLog), keyEquivalent: "l")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit Investing View", action: #selector(quit), keyEquivalent: "q")
        item.menu = menu

        Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in self?.refresh() }
        openChart()
    }

    // Spotlight / Finder "open" while already running -> just open the chart
    func applicationShouldHandleReopen(_ s: NSApplication, hasVisibleWindows: Bool) -> Bool { openChart(); return false }

    func applicationWillTerminate(_ n: Notification) { stopServer() }

    // ---- server

    func probe(_ done: @escaping (Probe) -> Void) {
        var req = URLRequest(url: url.appendingPathComponent("api/health"))
        req.timeoutInterval = 2.5
        req.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            let r: Probe
            if let h = resp as? HTTPURLResponse {
                let j = (try? JSONSerialization.jsonObject(with: data ?? Data())) as? [String: Any] ?? [:]
                if j["app"] as? String != "investingview" { r = .other }
                else if h.statusCode == 200 { r = .investingView }
                else { r = .sick(j["problem"] as? String ?? "unknown problem") }
            } else { r = .nothing }
            DispatchQueue.main.async { done(r) }
        }.resume()
    }

    @objc func openChart() {
        probe { [weak self] p in
            guard let self else { return }
            switch p {
            case .investingView: NSWorkspace.shared.open(self.url); self.refresh()
            case .sick(let why): self.show("⚠ Server has a problem: \(why)", up: false); self.restart()
            case .other: self.show("⚠ Port \(self.cfg.port) is used by another program", up: false)
            case .nothing: self.startServer(thenOpen: true)
            }
        }
    }

    func startServer(thenOpen: Bool) {
        if server?.isRunning == true || waiting != nil { return }
        // Touch the repo from the app itself first: this is what triggers macOS's one-time Desktop prompt.
        guard FileManager.default.contents(atPath: cfg.repo + "/server.py") != nil else {
            show("⚠ No access to the project folder", up: false)
            alert("No access to the project folder",
                  "Allow it in System Settings → Privacy & Security → Files and Folders → Investing View → Desktop Folder, then click Open Investing View again.")
            return
        }
        if let size = try? FileManager.default.attributesOfItem(atPath: logPath)[.size] as? Int, size > 5_000_000 {   // keep one old log
            try? FileManager.default.removeItem(atPath: logPath + ".1")
            try? FileManager.default.moveItem(atPath: logPath, toPath: logPath + ".1")
        }
        if !FileManager.default.fileExists(atPath: logPath) { FileManager.default.createFile(atPath: logPath, contents: nil) }
        let log = FileHandle(forWritingAtPath: logPath)
        log?.seekToEndOfFile()
        log?.write("--- \(Date()) started by the menu bar app\n".data(using: .utf8)!)

        let p = Process()
        p.executableURL = URL(fileURLWithPath: cfg.python)
        p.arguments = ["-u", "server.py"]
        p.currentDirectoryURL = URL(fileURLWithPath: cfg.repo)
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
        env["PORT"] = String(cfg.port)
        p.environment = env
        p.standardOutput = log
        p.standardError = log
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                guard let self, self.server === proc else { return }
                self.server = nil
                if !self.stopping { self.show("⚠ Server stopped (exit \(proc.terminationStatus)), see log", up: false) }
            }
        }
        do { try p.run() } catch {
            show("⚠ Can't start python", up: false)
            alert("Can't start the server", "\(cfg.python): \(error.localizedDescription)")
            return
        }
        server = p
        show("○ Starting…", up: false)

        // wait until it answers (max 20 s), then open the chart
        var tries = 0
        waiting = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] t in
            guard let self else { t.invalidate(); return }
            tries += 1
            self.probe { p in
                guard self.waiting === t else { return }
                if case .investingView = p {
                    t.invalidate(); self.waiting = nil
                    self.refresh()
                    if thenOpen { NSWorkspace.shared.open(self.url) }
                } else if tries >= 40 || self.server == nil {
                    t.invalidate(); self.waiting = nil
                    if self.server != nil { self.show("⚠ Server doesn't answer, see log", up: false) }
                }
            }
        }
    }

    func stopServer() {
        guard let p = server, p.isRunning else { server = nil; return }
        stopping = true
        p.terminate()                                       // SIGTERM
        let deadline = Date().addingTimeInterval(3)
        while p.isRunning && Date() < deadline { usleep(100_000) }
        if p.isRunning { kill(p.processIdentifier, SIGKILL) }
        server = nil
        stopping = false
    }

    @objc func restart() {
        guard server != nil else { return }                 // a server started by hand is not ours to restart
        stopServer()
        startServer(thenOpen: false)
    }

    @objc func openLog() { NSWorkspace.shared.open(URL(fileURLWithPath: logPath)) }

    @objc func quit() { NSApp.terminate(nil) }              // applicationWillTerminate stops our server

    // ---- status

    func refresh() {
        if waiting != nil { return }
        probe { [weak self] p in
            guard let self, self.waiting == nil else { return }
            if case .sick = p { self.sickCount += 1 } else { self.sickCount = 0 }
            switch p {
            case .sick(let why):
                self.show("⚠ Server has a problem: \(why)", up: false)
                if self.sickCount >= 3, self.server != nil, Date().timeIntervalSince(self.lastHeal) > 3600 {
                    self.lastHeal = Date(); self.sickCount = 0; self.restart()
                }
            case .investingView:
                self.external = self.server == nil
                self.show(self.external ? "● Running on localhost:\(self.cfg.port) (started outside the app)"
                                        : "● Running on localhost:\(self.cfg.port)", up: true)
            case .other: self.show("⚠ Port \(self.cfg.port) is used by another program", up: false)
            case .nothing:
                if !self.statusLine.title.hasPrefix("⚠") { self.show("○ Stopped (Open starts it)", up: false) }
            }
        }
    }

    func show(_ text: String, up: Bool) {
        statusLine.title = text
        restartItem.isEnabled = server != nil
        item.button?.appearsDisabled = !up
    }

    func alert(_ title: String, _ text: String) {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert(); a.messageText = title; a.informativeText = text; a.runModal()
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)                         // menu bar only, no Dock icon
app.run()
