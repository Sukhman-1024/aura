import Cocoa
import Foundation

let fm = FileManager.default
let appURL = Bundle.main.bundleURL
let rootURL = appURL.deletingLastPathComponent()

func showAlert(title: String, message: String) {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    app.activate(ignoringOtherApps: true)
    let alert = NSAlert()
    alert.alertStyle = .warning
    alert.messageText = title
    alert.informativeText = message
    alert.addButton(withTitle: "OK")
    alert.runModal()
}

func checkRunning(port: Int) -> Bool {
    guard let url = URL(string: "http://127.0.0.1:\(port)/api/state") else { return false }
    var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 0.7)
    req.httpMethod = "GET"
    let sem = DispatchSemaphore(value: 0)
    var ok = false
    URLSession.shared.dataTask(with: req) { _, resp, _ in
        if let http = resp as? HTTPURLResponse, http.statusCode == 200 {
            ok = true
        }
        sem.signal()
    }.resume()
    _ = sem.wait(timeout: .now() + 0.9)
    return ok
}

func sendShutdownRequest(port: Int) {
    guard let url = URL(string: "http://127.0.0.1:\(port)/api/shutdown") else { return }
    var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 2.0)
    req.httpMethod = "POST"
    req.setValue("application/json", forHTTPHeaderField: "Content-Type")
    req.httpBody = Data("{}".utf8)
    let sem = DispatchSemaphore(value: 0)
    URLSession.shared.dataTask(with: req) { _, _, _ in
        sem.signal()
    }.resume()
    _ = sem.wait(timeout: .now() + 2.2)
}

func openDesktopWindow(port: Int) {
    let urlString = "http://127.0.0.1:\(port)"
    let homeApps = NSHomeDirectory() + "/Applications"
    let browsers = [
        ("/Applications/Google Chrome.app", "Google Chrome"),
        ("\(homeApps)/Google Chrome.app", "Google Chrome"),
        ("/Applications/Microsoft Edge.app", "Microsoft Edge"),
        ("\(homeApps)/Microsoft Edge.app", "Microsoft Edge"),
    ]
    for (appPath, appName) in browsers {
        if fm.fileExists(atPath: appPath) {
            let openProc = Process()
            openProc.executableURL = URL(fileURLWithPath: "/usr/bin/open")
            openProc.arguments = [
                "-na", appName, "--args",
                "--app=\(urlString)",
                "--window-size=1080,780",
                "--window-position=200,100",
            ]
            openProc.standardOutput = FileHandle.nullDevice
            openProc.standardError = FileHandle.nullDevice
            if (try? openProc.run()) != nil {
                return
            }
        }
    }
    if let webURL = URL(string: urlString) {
        NSWorkspace.shared.open(webURL)
    }
}

func verifyPython(_ path: String) -> Bool {
    guard fm.isExecutableFile(atPath: path) else { return false }
    let proc = Process()
    proc.executableURL = URL(fileURLWithPath: path)
    proc.arguments = ["-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)"]
    proc.standardOutput = FileHandle.nullDevice
    proc.standardError = FileHandle.nullDevice
    do {
        try proc.run()
        proc.waitUntilExit()
        return proc.terminationStatus == 0
    } catch {
        return false
    }
}

func findDataDirectory() -> URL? {
    let candidates = [
        rootURL.appendingPathComponent("data"),
        rootURL,
        appURL.appendingPathComponent("Contents/Resources/data"),
    ]
    for dir in candidates {
        var isDir: ObjCBool = false
        if fm.fileExists(atPath: dir.path, isDirectory: &isDir), isDir.boolValue {
            let mainPy = dir.appendingPathComponent("aura_core/main.py").path
            let uiHtml = dir.appendingPathComponent("ui/index.html").path
            if fm.fileExists(atPath: mainPy) || fm.fileExists(atPath: uiHtml) {
                return dir
            }
        }
    }
    return nil
}

final class AuraTrayController: NSObject, NSApplicationDelegate {
    private let port: Int
    private let process: Process
    private let sourceRootPath: String
    private var statusItem: NSStatusItem?
    private var isStopping = false

    init(port: Int, process: Process, sourceRootPath: String) {
        self.port = port
        self.process = process
        self.sourceRootPath = sourceRootPath
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let btn = item.button {
            if let icon = NSApp.applicationIconImage?.copy() as? NSImage {
                icon.size = NSSize(width: 18, height: 18)
                btn.image = icon
            } else {
                btn.title = "A"
            }
            btn.toolTip = "A.U.R.A. 2.0 (127.0.0.1:\(port))"
        }

        let menu = NSMenu()
        let statusRow = NSMenuItem(title: "A.U.R.A. 2.0 · Localhost :\(port)", action: nil, keyEquivalent: "")
        statusRow.isEnabled = false
        menu.addItem(statusRow)
        menu.addItem(NSMenuItem.separator())

        let openItem = NSMenuItem(title: "Open AURA Window", action: #selector(openWindow), keyEquivalent: "o")
        openItem.target = self
        menu.addItem(openItem)

        let quitItem = NSMenuItem(title: "Stop Local Hosting & Quit", action: #selector(stopAndQuit), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)

        item.menu = menu
        self.statusItem = item

        process.terminationHandler = { _ in
            DispatchQueue.main.async {
                NSApp.terminate(nil)
            }
        }

        NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.willUnmountNotification,
            object: nil,
            queue: .main
        ) { [weak self] note in
            guard let self = self else { return }
            if let volURL = note.userInfo?[NSWorkspace.volumeURLUserInfoKey] as? URL,
               self.sourceRootPath.hasPrefix(volURL.path) {
                self.stopAndQuit()
            }
        }
    }

    @objc func openWindow() {
        openDesktopWindow(port: port)
    }

    @objc func stopAndQuit() {
        if isStopping { return }
        isStopping = true
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            sendShutdownRequest(port: self.port)
            let deadline = Date().addingTimeInterval(3.5)
            while self.process.isRunning && Date() < deadline {
                Thread.sleep(forTimeInterval: 0.1)
            }
            if self.process.isRunning {
                self.process.terminate()
                let termDeadline = Date().addingTimeInterval(1.5)
                while self.process.isRunning && Date() < termDeadline {
                    Thread.sleep(forTimeInterval: 0.1)
                }
            }
            DispatchQueue.main.async {
                NSApp.terminate(nil)
            }
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)

// Probe folder permission first so macOS Documents TCC denials yield an actionable prompt
do {
    _ = try fm.contentsOfDirectory(atPath: rootURL.path)
} catch {
    let nsErr = error as NSError
    if nsErr.domain == NSCocoaErrorDomain && (nsErr.code == NSFileReadNoPermissionError || nsErr.code == 257) ||
       (nsErr.domain == NSPOSIXErrorDomain && (nsErr.code == Int(EPERM) || nsErr.code == Int(EACCES))) {
        showAlert(
            title: "A.U.R.A. Folder Access Needed",
            message: "macOS blocked AURA from accessing \(rootURL.path).\n\nPlease allow AURA under System Settings > Privacy & Security > Files & Folders (Documents), then reopen AURA."
        )
        exit(1)
    }
}

guard let targetData = findDataDirectory() else {
    showAlert(
        title: "A.U.R.A. Launch Error",
        message: "Could not find A.U.R.A. data directory next to \(appURL.lastPathComponent)."
    )
    exit(1)
}

if checkRunning(port: 2872) {
    openDesktopWindow(port: 2872)
    exit(0)
}

var candidates: [String] = [
    targetData.appendingPathComponent("python/bin/python3").path,
    rootURL.appendingPathComponent("runtime/mac-arm64/python/bin/python3").path,
    "/opt/homebrew/bin/python3",
    "/usr/local/bin/python3",
    "/Library/Frameworks/Python.framework/Versions/Current/bin/python3",
    "/Library/Developer/CommandLineTools/usr/bin/python3",
]
for minor in [13, 12, 11, 10, 9] {
    candidates.append("/Library/Frameworks/Python.framework/Versions/3.\(minor)/bin/python3")
}
if fm.isExecutableFile(atPath: "/Library/Developer/CommandLineTools/usr/bin/python3") ||
   fm.fileExists(atPath: "/Applications/Xcode.app") {
    candidates.append("/usr/bin/python3")
}

let pythonBin = candidates.first(where: verifyPython)
guard let pythonPath = pythonBin else {
    showAlert(
        title: "Python 3.9+ Required",
        message: "Python 3.9+ was not detected on this Mac. Please install Python 3 (from python.org or Homebrew) to run A.U.R.A."
    )
    exit(1)
}

let binPath = targetData.appendingPathComponent("bin").path
for exeName in ["llama-server", "aura-ocr"] {
    let p = "\(binPath)/\(exeName)"
    if fm.fileExists(atPath: p) {
        _ = try? fm.setAttributes([.posixPermissions: 0o755], ofItemAtPath: p)
    }
}

let logPath = (NSTemporaryDirectory() as NSString).appendingPathComponent("aura_backend.log")
fm.createFile(atPath: logPath, contents: nil, attributes: nil)
let logHandle = FileHandle(forWritingAtPath: logPath)
_ = try? logHandle?.truncate(atOffset: 0)

var env = ProcessInfo.processInfo.environment
env["PYTHONUNBUFFERED"] = "1"
env["PYTHONPATH"] = targetData.path
env["AURA_MANAGED_WINDOW"] = "1"
if let curPath = env["PATH"], !curPath.contains("/opt/homebrew/bin") {
    env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:\(curPath)"
} else if env["PATH"] == nil {
    env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
}

let launcher = Process()
launcher.executableURL = URL(fileURLWithPath: pythonPath)
launcher.arguments = ["-m", "aura_core.main"]
launcher.currentDirectoryURL = URL(fileURLWithPath: NSTemporaryDirectory())
launcher.environment = env
launcher.standardInput = FileHandle.nullDevice
if let lh = logHandle {
    launcher.standardOutput = lh
    launcher.standardError = lh
}

do {
    try launcher.run()
} catch {
    showAlert(title: "A.U.R.A. Launch Error", message: "Failed to start AURA backend: \(error.localizedDescription)")
    exit(1)
}

var detectedPort = 2872
var ready = false
for _ in 0..<45 {
    if let logData = fm.contents(atPath: logPath),
       let logStr = String(data: logData, encoding: .utf8),
       let range = logStr.range(of: "http://127.0.0.1:") {
        let tail = String(logStr[range.upperBound...])
        let digits = tail.prefix { $0.isNumber }
        if let p = Int(digits), p >= 2872, p < 3100 {
            detectedPort = p
        }
    }
    if checkRunning(port: detectedPort) {
        ready = true
        break
    }
    if !launcher.isRunning {
        break
    }
    Thread.sleep(forTimeInterval: 0.35)
}

if !ready {
    var errTail = ""
    if let logData = fm.contents(atPath: logPath),
       let logStr = String(data: logData, encoding: .utf8) {
        errTail = String(logStr.suffix(600)).trimmingCharacters(in: .whitespacesAndNewlines)
    }
    showAlert(
        title: "A.U.R.A. Launch Error",
        message: errTail.isEmpty
            ? "Failed to start AURA backend on http://127.0.0.1:\(detectedPort)."
            : "Failed to start AURA backend:\n\n\(errTail)"
    )
    exit(1)
}

openDesktopWindow(port: detectedPort)
let trayDelegate = AuraTrayController(port: detectedPort, process: launcher, sourceRootPath: rootURL.path)
app.delegate = trayDelegate
app.run()
