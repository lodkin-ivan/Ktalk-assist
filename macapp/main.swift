// Meetings Digest — нативная оболочка: окно с WKWebView + значок в строке меню.
// Сама логика — Python-сервер проекта (cli.py serve), который приложение запускает и останавливает.
import Cocoa
import WebKit
import UserNotifications

// Две сборки:
//  • установочная (package.sh): код и Python лежат внутри .app (Resources/app, Resources/python-<arch>),
//    данные — в ~/Library/Application Support/Meetings Digest;
//  • личная (build.sh): код и данные — в папке проекта (MDProjectDir), Python системный.
let bundledApp = Bundle.main.resourcePath.map { $0 + "/app" }
    .flatMap { FileManager.default.fileExists(atPath: $0 + "/cli.py") ? $0 : nil }
let projectDir = bundledApp
    ?? (Bundle.main.object(forInfoDictionaryKey: "MDProjectDir") as? String)
    ?? (NSHomeDirectory() + "/Documents/meetings-digest")
let dataDir: String? = bundledApp == nil ? nil : NSHomeDirectory() + "/Library/Application Support/Meetings Digest"

func machineArch() -> String {
    var info = utsname()
    uname(&info)
    let m = withUnsafeBytes(of: &info.machine) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
    return m.hasPrefix("arm") ? "arm64" : "x86_64"
}
let python: String = {
    if let res = Bundle.main.resourcePath {
        let p = res + "/python-\(machineArch())/bin/python3"
        if FileManager.default.isExecutableFile(atPath: p) { return p }
    }
    return "/usr/bin/python3"
}()
let logPath = NSHomeDirectory() + "/Library/Logs/MeetingsDigest.log"

func isPortFree(_ port: UInt16) -> Bool {
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    if fd < 0 { return false }
    defer { close(fd) }
    var addr = sockaddr_in()
    addr.sin_family = sa_family_t(AF_INET)
    addr.sin_port = port.bigEndian
    addr.sin_addr.s_addr = inet_addr("127.0.0.1")
    let res = withUnsafePointer(to: &addr) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
    }
    return res == 0
}

func jsString(_ s: String) -> String {
    let data = try! JSONSerialization.data(withJSONObject: [s])
    let arr = String(data: data, encoding: .utf8)!
    return String(arr.dropFirst().dropLast())
}

final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate,
                         NSMenuDelegate, NSWindowDelegate, UNUserNotificationCenterDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var server: Process?
    var port: UInt16 = 8765
    var quitting = false
    var serverReady = false
    var statusItem: NSStatusItem!
    var todayItem = NSMenuItem(title: "Сегодня: …", action: nil, keyEquivalent: "")
    var jobItem = NSMenuItem(title: "", action: nil, keyEquivalent: "")
    var extractItem: NSMenuItem!
    var lastEvent = 0
    var me = ""
    var notifyAllowed = false
    let startHidden = CommandLine.arguments.contains("--background")

    // MARK: запуск

    func applicationDidFinishLaunching(_ n: Notification) {
        buildMainMenu()
        buildStatusItem()
        buildWindow()
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.requestAuthorization(options: [.alert, .sound]) { ok, _ in self.notifyAllowed = ok }
        startServer()
        Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { _ in self.refreshToday() }
        Timer.scheduledTimer(withTimeInterval: 20, repeats: true) { _ in self.pollEvents() }
        if !startHidden { showWindow() }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showWindow()
        return true
    }

    func applicationWillTerminate(_ n: Notification) {
        quitting = true
        server?.terminate()
    }

    // MARK: сервер

    func startServer() {
        var p: UInt16 = 8765
        while p < 8800 && !isPortFree(p) { p += 1 }
        port = p
        FileManager.default.createFile(atPath: logPath, contents: nil)
        let log = FileHandle(forWritingAtPath: logPath)
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: python)
        proc.arguments = [projectDir + "/cli.py", "serve", "--port", String(port),
                          "--parent-pid", String(getpid())]
        proc.currentDirectoryURL = URL(fileURLWithPath: dataDir ?? projectDir)
        var env = ProcessInfo.processInfo.environment
        env["MD_APP_BUNDLE"] = Bundle.main.bundlePath
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if let d = dataDir {
            try? FileManager.default.createDirectory(atPath: d, withIntermediateDirectories: true)
            env["MD_DATA_DIR"] = d
        }
        proc.environment = env
        proc.standardOutput = log
        proc.standardError = log
        proc.terminationHandler = { [weak self] pr in
            DispatchQueue.main.async {
                guard let self = self, !self.quitting else { return }
                self.serverReady = false
                self.showError("Сервер остановился (код \(pr.terminationStatus)).")
            }
        }
        do {
            try proc.run()
            server = proc
        } catch {
            showError("Не удалось запустить \(python): \(error.localizedDescription)")
            return
        }
        waitForServer(attempt: 0)
    }

    func waitForServer(attempt: Int) {
        let url = URL(string: "http://127.0.0.1:\(port)/api/config")!
        URLSession.shared.dataTask(with: url) { data, resp, _ in
            DispatchQueue.main.async {
                if (resp as? HTTPURLResponse)?.statusCode == 200 {
                    self.serverReady = true
                    self.web.load(URLRequest(url: URL(string: "http://127.0.0.1:\(self.port)/")!))
                    self.refreshToday()
                } else if self.server?.isRunning == true {
                    // ждём сколько нужно: при первом запуске macOS может спрашивать доступ к «Документам»
                    if attempt == 30 { self.showWaiting() }
                    let delay = attempt < 30 ? 0.3 : 1.5
                    DispatchQueue.main.asyncAfter(deadline: .now() + delay) { self.waitForServer(attempt: attempt + 1) }
                }
            }
        }.resume()
    }

    func showWaiting() {
        web.loadHTMLString("""
            <html><body style="font:14px -apple-system;padding:30px;color:#555">
            <h2>Meetings Digest запускается…</h2>
            <p>Сервер ещё не ответил. Если macOS показывает запрос доступа к папке — нажми «Разрешить».
            Окно подключится само, как только сервер будет готов.</p>
            <p style="color:#999">Если запроса не видно: Системные настройки → Конфиденциальность и безопасность →
            Файлы и папки → Meetings Digest.</p></body></html>
            """, baseURL: nil)
    }

    func showError(_ msg: String) {
        let tail = (try? String(contentsOfFile: logPath, encoding: .utf8)).map { String($0.suffix(3000)) } ?? ""
        let esc = { (s: String) in s.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;") }
        web.loadHTMLString("""
            <html><body style="font:14px -apple-system;padding:30px;color:#333">
            <h2>Meetings Digest</h2><p>\(esc(msg))</p>
            <p>Код: <code>\(esc(projectDir))</code><br>Python: <code>\(esc(python))</code><br>Лог: <code>\(esc(logPath))</code></p>
            <pre style="background:#f4f4f2;padding:12px;white-space:pre-wrap">\(esc(tail))</pre></body></html>
            """, baseURL: nil)
        showWindow()
    }

    func api(_ path: String, method: String = "GET", body: [String: Any]? = nil,
             done: (([String: Any]?) -> Void)? = nil) {
        guard serverReady, let url = URL(string: "http://127.0.0.1:\(port)\(path)") else { done?(nil); return }
        var req = URLRequest(url: url)
        req.httpMethod = method
        if let body = body {
            req.httpBody = try? JSONSerialization.data(withJSONObject: body)
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        URLSession.shared.dataTask(with: req) { data, _, _ in
            let obj = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            DispatchQueue.main.async { done?(obj) }
        }.resume()
    }

    // MARK: окно

    func buildWindow() {
        let cfg = WKWebViewConfiguration()
        web = WKWebView(frame: .zero, configuration: cfg)
        web.uiDelegate = self
        web.navigationDelegate = self
        web.setValue(false, forKey: "drawsBackground")
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1320, height: 880),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Meetings Digest"
        window.isReleasedWhenClosed = false
        window.contentView = web
        window.minSize = NSSize(width: 760, height: 520)
        window.delegate = self
        if !window.setFrameUsingName("MainWindow") { window.center() }
        window.setFrameAutosaveName("MainWindow")
        web.loadHTMLString("<html><body style='font:14px -apple-system;color:#888;padding:30px'>Запуск…</body></html>",
                           baseURL: nil)
    }

    @objc func showWindow() {
        NSApp.setActivationPolicy(.regular)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    // ссылки на внешние сайты — в обычный браузер
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, action.navigationType == .linkActivated,
           url.scheme == "mailto" || (url.host != nil && url.host != "127.0.0.1") {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    // alert / confirm / prompt из страницы
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Отмена")
        a.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let a = NSAlert()
        a.messageText = prompt
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        field.stringValue = defaultText ?? ""
        a.accessoryView = field
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Отмена")
        a.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn ? field.stringValue : nil) }
    }

    // MARK: меню

    func buildMainMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem(); main.addItem(appItem)
        let app = NSMenu()
        app.addItem(withTitle: "О Meetings Digest", action: #selector(showAbout), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "Настройки…", action: #selector(openSettings), keyEquivalent: ",")
        app.addItem(.separator())
        app.addItem(withTitle: "Скрыть", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "Выйти", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = app

        let editItem = NSMenuItem(); main.addItem(editItem)
        let edit = NSMenu(title: "Правка")
        edit.addItem(withTitle: "Отменить", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Повторить", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Вырезать", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Копировать", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Вставить", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Выбрать все", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit

        let viewItem = NSMenuItem(); main.addItem(viewItem)
        let view = NSMenu(title: "Вид")
        view.addItem(withTitle: "Обновить", action: #selector(reloadPage), keyEquivalent: "r")
        viewItem.submenu = view

        let winItem = NSMenuItem(); main.addItem(winItem)
        let win = NSMenu(title: "Окно")
        win.addItem(withTitle: "Свернуть", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Закрыть", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = win
        NSApp.windowsMenu = win

        let helpItem = NSMenuItem(); main.addItem(helpItem)
        let help = NSMenu(title: "Справка")
        help.addItem(withTitle: "Справка Meetings Digest", action: #selector(openHelp), keyEquivalent: "?")
        help.addItem(withTitle: "Открыть лог", action: #selector(openLog), keyEquivalent: "")
        if dataDir != nil { help.addItem(withTitle: "Показать папку данных", action: #selector(openDataDir), keyEquivalent: "") }
        helpItem.submenu = help
        NSApp.helpMenu = help
        NSApp.mainMenu = main
    }

    func buildStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let img = NSImage(systemSymbolName: "calendar.badge.clock", accessibilityDescription: "Meetings Digest")
        img?.isTemplate = true
        statusItem.button?.image = img
        let menu = NSMenu()
        menu.delegate = self
        todayItem.isEnabled = false
        jobItem.isEnabled = false
        jobItem.isHidden = true
        menu.addItem(todayItem)
        menu.addItem(jobItem)
        menu.addItem(.separator())
        menu.addItem(withTitle: "Открыть Meetings Digest", action: #selector(showWindow), keyEquivalent: "")
        extractItem = menu.addItem(withTitle: "Извлечь договорённости по новым встречам", action: #selector(extractNow), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Настройки…", action: #selector(openSettings), keyEquivalent: "")
        menu.addItem(withTitle: "Выйти", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "")
        statusItem.menu = menu
    }

    func menuNeedsUpdate(_ menu: NSMenu) { refreshToday() }

    func refreshToday() {
        api("/api/today") { d in
            guard let d = d else { self.todayItem.title = "Сервер запускается…"; return }
            self.me = d["me"] as? String ?? ""
            let total = d["total"] as? String ?? "—"
            let n = d["meetings"] as? Int ?? 0
            let pending = d["pending"] as? Int ?? 0
            self.todayItem.title = self.me.isEmpty ? "Выбери себя в окне приложения"
                : "Сегодня: \(total) · встреч: \(n)" + (pending > 0 ? " · без договорённостей: \(pending)" : "")
            if let job = d["job"] as? [String: Any], job["running"] as? Bool == true {
                let auto = job["auto"] as? Bool == true ? "Автоизвлечение" : "Извлечение"
                self.jobItem.title = "\(auto): \(job["done"] ?? 0)/\(job["total"] ?? 0)"
                self.jobItem.isHidden = false
                self.extractItem.isEnabled = false
            } else {
                self.jobItem.isHidden = true
                self.extractItem.isEnabled = true
            }
            self.statusItem.button?.toolTip = self.todayItem.title
        }
    }

    @objc func extractNow() {
        api("/api/run", method: "POST", body: ["me": me]) { r in
            if let err = r?["error"] as? String { self.notify("Meetings Digest", err, meeting: "") }
            else if let total = r?["total"] as? Int, total == 0 { self.notify("Meetings Digest", "Новых встреч для извлечения нет.", meeting: "") }
            self.refreshToday()
            self.web.evaluateJavaScript("typeof poll === 'function' && poll()")
        }
    }

    @objc func openSettings() {
        showWindow()
        web.evaluateJavaScript("window.openAppSettings && window.openAppSettings()")
    }

    @objc func showAbout() {
        let credits = NSMutableAttributedString(
            string: "Время на встречах, договорённости и саммари по расшифровкам Ktalk-assist.\n\nВопросы и предложения — в Issues репозитория проекта на GitHub.",
            attributes: [.font: NSFont.systemFont(ofSize: 11), .foregroundColor: NSColor.secondaryLabelColor])
        let para = NSMutableParagraphStyle(); para.alignment = .center
        credits.addAttribute(.paragraphStyle, value: para, range: NSRange(location: 0, length: credits.length))
        NSApp.activate(ignoringOtherApps: true)
        NSApp.orderFrontStandardAboutPanel(options: [.credits: credits])
    }

    @objc func openHelp() {
        showWindow()
        web.evaluateJavaScript("window.openHelp && window.openHelp()")
    }

    @objc func openLog() { NSWorkspace.shared.open(URL(fileURLWithPath: logPath)) }

    @objc func openDataDir() { NSWorkspace.shared.open(URL(fileURLWithPath: dataDir ?? projectDir)) }

    @objc func reloadPage() {
        if serverReady { web.reload() }
        else if server?.isRunning == true { waitForServer(attempt: 0) }
        else { startServer() }
    }

    func windowWillClose(_ notification: Notification) {
        // окно закрыто — остаёмся только в строке меню
        NSApp.setActivationPolicy(.accessory)
    }

    // MARK: уведомления

    func pollEvents() {
        api("/api/events?after=\(lastEvent)") { d in
            guard let events = d?["events"] as? [[String: Any]] else { return }
            for e in events {
                self.lastEvent = max(self.lastEvent, e["id"] as? Int ?? 0)
                self.notify(e["title"] as? String ?? "", e["body"] as? String ?? "", meeting: e["meeting"] as? String ?? "")
            }
            if !events.isEmpty { self.refreshToday() }
        }
    }

    func notify(_ title: String, _ body: String, meeting: String) {
        let c = UNMutableNotificationContent()
        c.title = title
        c.body = body
        c.sound = .default
        c.userInfo = ["meeting": meeting]
        let req = UNNotificationRequest(identifier: UUID().uuidString, content: c, trigger: nil)
        UNUserNotificationCenter.current().add(req) { err in
            if err != nil {  // уведомления запрещены/недоступны — запасной путь через AppleScript
                let script = "display notification \(jsString(body)) with title \(jsString(title))"
                let p = Process()
                p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
                p.arguments = ["-e", script]
                try? p.run()
            }
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .sound])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        let mid = response.notification.request.content.userInfo["meeting"] as? String ?? ""
        DispatchQueue.main.async {
            self.showWindow()
            if !mid.isEmpty { self.web.evaluateJavaScript("openMeeting(\(jsString(mid)), 'summary')") }
        }
        done()
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(CommandLine.arguments.contains("--background") ? .accessory : .regular)
app.run()
