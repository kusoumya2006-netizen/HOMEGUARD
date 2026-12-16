import Cocoa
import Foundation
import WebKit

final class HomeguardAppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    private var window: NSWindow?
    private var webView: WKWebView?
    private var backendProcess: Process?
    private var didSpawnBackend = false
    private let readinessURL = URL(string: "http://127.0.0.1:8443/readyz")!
    private let dashboardURL = URL(string: "http://127.0.0.1:8443/")!

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupMainMenu()
        setupWindow()
        ensureBackendAndLoad()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        true
    }

    func applicationWillTerminate(_ notification: Notification) {
        if didSpawnBackend, let proc = backendProcess, proc.isRunning {
            proc.terminate()
            proc.waitUntilExit()
        }
    }

    private func resolveRepoRoot() -> URL? {
        let fm = FileManager.default
        if let envRoot = ProcessInfo.processInfo.environment["HOMEGUARD_REPO_ROOT"],
           !envRoot.isEmpty,
           fm.fileExists(atPath: envRoot) {
            return URL(fileURLWithPath: envRoot, isDirectory: true)
        }
        if let plistRoot = Bundle.main.object(forInfoDictionaryKey: "HomeguardRepoRoot") as? String,
           !plistRoot.isEmpty,
           fm.fileExists(atPath: plistRoot) {
            return URL(fileURLWithPath: plistRoot, isDirectory: true)
        }
        var cur = Bundle.main.bundleURL.deletingLastPathComponent()
        for _ in 0..<6 {
            let py = cur.appendingPathComponent("pyproject.toml").path
            if fm.fileExists(atPath: py) {
                return cur
            }
            cur = cur.deletingLastPathComponent()
        }
        return nil
    }

    private func setupMainMenu() {
        let mainMenu = NSMenu()
        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)

        let appMenu = NSMenu()
        appMenu.addItem(
            withTitle: "Reload HOMEGUARD",
            action: #selector(reloadDashboard),
            keyEquivalent: "r"
        )
        appMenu.addItem(
            withTitle: "Open in Default Browser",
            action: #selector(openInBrowser),
            keyEquivalent: "o"
        )
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(
            withTitle: "Quit HOMEGUARD AI",
            action: #selector(NSApplication.terminate(_:)),
            keyEquivalent: "q"
        )
        appMenuItem.submenu = appMenu
        NSApp.mainMenu = mainMenu
    }

    private func setupWindow() {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        let wv = WKWebView(frame: .zero, configuration: config)
        wv.navigationDelegate = self

        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1360, height: 860),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        win.title = "HOMEGUARD AI — Smart Home Parent Dashboard"
        win.center()
        win.contentView = wv
        win.makeKeyAndOrderFront(nil)

        let bootHTML = """
        <!doctype html>
        <html>
        <head><meta charset="utf-8"><style>
        body { font-family: -apple-system, BlinkMacSystemFont, sans-serif; background: #f8f5ef; color: #24211d;
               display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }
        .card { background: #fffdf9; border: 1px solid #e4ded3; border-radius: 16px; padding: 32px 40px; max-width: 460px; }
        h1 { margin: 0 0 8px 0; font-size: 22px; }
        p { margin: 0; color: #5b554c; line-height: 1.5; }
        </style></head>
        <body><div class="card"><h1>Starting HOMEGUARD AI</h1>
        <p>Connecting to local encrypted hub on 127.0.0.1:8443...</p></div></body></html>
        """
        wv.loadHTMLString(bootHTML, baseURL: nil)

        self.window = win
        self.webView = wv
    }

    @objc private func reloadDashboard() {
        webView?.load(URLRequest(url: dashboardURL))
    }

    @objc private func openInBrowser() {
        NSWorkspace.shared.open(dashboardURL)
    }

    private func checkBackendReady(completion: @escaping @Sendable (Bool) -> Void) {
        var req = URLRequest(url: readinessURL)
        req.timeoutInterval = 1.0
        let cfg = URLSessionConfiguration.ephemeral
        cfg.connectionProxyDictionary = [:]
        let session = URLSession(configuration: cfg)
        session.dataTask(with: req) { _, resp, err in
            let ok = err == nil && (resp as? HTTPURLResponse)?.statusCode == 200
            DispatchQueue.main.async {
                completion(ok)
            }
        }.resume()
    }

    private func ensureBackendAndLoad() {
        checkBackendReady { [weak self] alreadyUp in
            guard let self = self else { return }
            if alreadyUp {
                self.webView?.load(URLRequest(url: self.dashboardURL))
                return
            }
            self.startLocalBackend()
            self.pollUntilReady(attemptsRemaining: 30)
        }
    }

    private func pollUntilReady(attemptsRemaining: Int) {
        if attemptsRemaining <= 0 {
            let errHTML = """
            <!doctype html><html><body style="font-family:-apple-system;background:#f8f5ef;padding:40px;color:#24211d;">
            <h2>HOMEGUARD backend did not become ready on 127.0.0.1:8443</h2>
            <p>Verify <code>.venv</code> and <code>local_dev_data</code>, then relaunch or inspect logs.</p>
            </body></html>
            """
            webView?.loadHTMLString(errHTML, baseURL: nil)
            return
        }
        checkBackendReady { [weak self] ready in
            guard let self = self else { return }
            if ready {
                self.webView?.load(URLRequest(url: self.dashboardURL))
            } else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
                    self.pollUntilReady(attemptsRemaining: attemptsRemaining - 1)
                }
            }
        }
    }

    private func startLocalBackend() {
        guard let repo = resolveRepoRoot() else { return }
        let venvPython = repo.appendingPathComponent(".venv/bin/python").path
        guard FileManager.default.isExecutableFile(atPath: venvPython) else { return }

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: venvPython)
        proc.currentDirectoryURL = repo
        proc.arguments = ["-m", "homeguard.app"]

        var env = ProcessInfo.processInfo.environment
        env["HOMEGUARD_APP__ENVIRONMENT"] = env["HOMEGUARD_APP__ENVIRONMENT"] ?? "development"
        env["HOMEGUARD_PERSISTENCE__DATA_DIR"] = repo.appendingPathComponent("local_dev_data").path
        env["PYTHONPATH"] = repo.appendingPathComponent("backend").path
        proc.environment = env

        let devNull = FileHandle.nullDevice
        proc.standardOutput = devNull
        proc.standardError = devNull

        do {
            try proc.run()
            self.backendProcess = proc
            self.didSpawnBackend = true
        } catch {
            self.backendProcess = nil
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = HomeguardAppDelegate()
app.delegate = delegate
app.activate(ignoringOtherApps: true)
app.run()
