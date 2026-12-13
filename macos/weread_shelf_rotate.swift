#!/usr/bin/env swift
// WeRead macOS Pure-Background Two-Folder Rotator (`本周荐书` <-> `历史荐书`)
// Invariants:
// - NEVER calls `activate` or steals window focus (`isActive == false` throughout)
// - NEVER synthesizes `CGEvent` mouse movement
// - Always closes `/Applications/WeRead.app` cleanly via AppleEvent `quit` on exit
//
// Usage:
//   swift weread_shelf_rotate.swift [--out /tmp/res.json] [--prompt-ax] status
//   swift weread_shelf_rotate.swift [--out /tmp/res.json] check-ax
//   swift weread_shelf_rotate.swift [--out /tmp/res.json] archive-weekly [--active-group 本周荐书] [--archive-group 历史荐书]
//   swift weread_shelf_rotate.swift [--out /tmp/res.json] move-to-group <分组名> <书名关键词1> [<书名关键词2> ...]
//   swift weread_shelf_rotate.swift [--out /tmp/res.json] rotate <新书关键词1> [<新书关键词2> ...]

import ApplicationServices
import AppKit
import Foundation

let BUNDLE_ID = "com.tencent.weread"
let APP_PATH = "/Applications/WeRead.app"
var logMessages: [String] = []
var errMessages: [String] = []
var outJsonPath: String? = nil
var activeGroupName = "本周荐书"
var archiveGroupName = "历史荐书"

func waitRL(_ sec: Double) {
    RunLoop.current.run(until: Date(timeIntervalSinceNow: sec))
}

func logInfo(_ msg: String) {
    logMessages.append(msg)
    print(msg)
}

func logErr(_ msg: String) {
    errMessages.append(msg)
    fputs(msg + "\n", stderr)
}

func writeResultJson(ok: Bool, axTrusted: Bool) {
    guard let p = outJsonPath else { return }
    let payload: [String: Any] = [
        "ok": ok,
        "ax_trusted": axTrusted,
        "logs": logMessages,
        "errors": errMessages,
        "finished_at": ISO8601DateFormatter().string(from: Date())
    ]
    if let data = try? JSONSerialization.data(withJSONObject: payload, options: [.prettyPrinted]) {
        try? data.write(to: URL(fileURLWithPath: p))
    }
}

func strAttr(_ el: AXUIElement, _ attr: String) -> String {
    var v: CFTypeRef?
    if AXUIElementCopyAttributeValue(el, attr as CFString, &v) == .success, let s = v as? String {
        return s
    }
    return ""
}

func findElements(_ root: AXUIElement, maxDepth: Int = 28, matching pred: (AXUIElement, String, String, String) -> Bool) -> [AXUIElement] {
    var res: [AXUIElement] = []
    func walk(_ el: AXUIElement, _ depth: Int) {
        if depth > maxDepth { return }
        let r = strAttr(el, kAXRoleAttribute)
        let t = strAttr(el, kAXTitleAttribute)
        let d = strAttr(el, kAXDescriptionAttribute)
        if pred(el, r, t, d) { res.append(el) }
        var ch: CFTypeRef?
        if AXUIElementCopyAttributeValue(el, kAXChildrenAttribute as CFString, &ch) == .success, let arr = ch as? [AXUIElement] {
            for c in arr { walk(c, depth + 1) }
        }
    }
    walk(root, 0)
    return res
}

func press(_ el: AXUIElement) -> Bool {
    return AXUIElementPerformAction(el, kAXPressAction as CFString) == .success
}

func quitWeReadCleanly() {
    let proc = Process()
    proc.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
    proc.arguments = ["-e", "tell application id \"\(BUNDLE_ID)\" to quit"]
    try? proc.run()
    proc.waitUntilExit()
    for _ in 0..<25 {
        if NSWorkspace.shared.runningApplications.first(where: { $0.bundleIdentifier == BUNDLE_ID }) == nil {
            waitRL(0.5)
            return
        }
        waitRL(0.2)
    }
}

func launchSilentlyAndGetWindow() throws -> (NSRunningApplication, AXUIElement) {
    guard FileManager.default.fileExists(atPath: APP_PATH) else {
        throw NSError(domain: "WeReadRotate", code: 2, userInfo: [NSLocalizedDescriptionKey: "未安装 \(APP_PATH)（请从 Mac App Store 安装微信读书）"])
    }
    if NSWorkspace.shared.runningApplications.first(where: { $0.bundleIdentifier == BUNDLE_ID }) == nil {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        proc.arguments = ["-g", "-a", APP_PATH]
        try? proc.run()
        proc.waitUntilExit()
    }

    for _ in 0..<45 {
        if let app = NSWorkspace.shared.runningApplications.first(where: { $0.bundleIdentifier == BUNDLE_ID }) {
            let axApp = AXUIElementCreateApplication(app.processIdentifier)
            var winRef: CFTypeRef?
            AXUIElementCopyAttributeValue(axApp, kAXWindowsAttribute as CFString, &winRef)
            if let win = (winRef as? [AXUIElement])?.first {
                if !findElements(win, matching: { _, r, _, d in r == "AXRadioButton" && d == "书架" }).isEmpty ||
                   !findElements(win, matching: { _, r, _, d in r == "AXButton" && (d == "返回" || d == "选择") }).isEmpty {
                    return (app, win)
                }
                if !findElements(win, matching: { _, _, t, d in d.contains("登录") || t.contains("登录") }).isEmpty {
                    throw NSError(domain: "WeReadRotate", code: 3, userInfo: [NSLocalizedDescriptionKey: "WeRead.app 尚未扫码登录微信读书账号"])
                }
            }
        }
        waitRL(0.35)
    }
    throw NSError(domain: "WeReadRotate", code: 3, userInfo: [NSLocalizedDescriptionKey: "后台拉起 WeRead.app 超时，未检测到已登录的书架窗口"])
}

func ensureMainShelf(_ win: AXUIElement) {
    for _ in 0..<3 {
        if let cancelBtn = findElements(win, matching: { _, r, _, d in r == "AXButton" && (d == "取消" || d == "取 消") }).first {
            _ = press(cancelBtn)
            waitRL(0.4)
        }
        if let backBtn = findElements(win, matching: { _, r, _, d in r == "AXButton" && d == "返回" }).first {
            _ = press(backBtn)
            waitRL(0.5)
        }
    }
    for _ in 0..<6 {
        if !findElements(win, matching: { _, r, _, d in r == "AXButton" && d == "选择" }).isEmpty {
            return
        }
        if let shelfTab = findElements(win, matching: { _, r, _, d in r == "AXRadioButton" && d == "书架" }).first {
            _ = press(shelfTab)
        }
        waitRL(0.7)
    }
}

func syncShelf(_ win: AXUIElement) {
    ensureMainShelf(win)
    if let rTab = findElements(win, matching: { _, r, _, d in r == "AXRadioButton" && d == "阅读" }).first {
        _ = press(rTab)
        waitRL(0.6)
    }
    if let sTab = findElements(win, matching: { _, r, _, d in r == "AXRadioButton" && d == "书架" }).first {
        _ = press(sTab)
        waitRL(1.4)
    }
    if let topItem = findElements(win, matching: { _, _, _, d in d.hasSuffix(",分组") }).first {
        AXUIElementPerformAction(topItem, "AXScrollUpByPage" as CFString)
        waitRL(1.2)
    }
    if let updBtn = findElements(win, matching: { _, r, _, d in r == "AXButton" && d == "更新" }).first {
        _ = press(updBtn)
        waitRL(0.5)
    }
    if let defBtn = findElements(win, matching: { _, r, _, d in r == "AXButton" && d == "默认" }).first {
        _ = press(defBtn)
        waitRL(0.5)
    }
}

func archiveWeeklyToHistory(_ win: AXUIElement, _ app: NSRunningApplication) throws {
    syncShelf(win)
    guard let weeklyFolder = findElements(win, matching: { _, _, _, d in d == "\(activeGroupName),分组" }).first else {
        logInfo("当前书架无「\(activeGroupName)」分组（或本期为空），跳过旧书归档。")
        return
    }
    _ = press(weeklyFolder)
    waitRL(0.8)

    var allBtnOpt: AXUIElement? = nil
    for _ in 0..<4 {
        if let ab = findElements(win, matching: { _, r, _, d in r == "AXButton" && d == "全选" }).first {
            allBtnOpt = ab
            break
        }
        let selBtns = findElements(win, matching: { _, r, _, d in r == "AXButton" && d == "选择" })
        if let innerSel = selBtns.last {
            _ = press(innerSel)
        }
        waitRL(0.6)
    }
    guard let allBtn = allBtnOpt else {
        ensureMainShelf(win)
        throw NSError(domain: "WeReadRotate", code: 5, userInfo: [NSLocalizedDescriptionKey: "「\(activeGroupName)」内未能进入选择模式或未找到「全选」按钮"])
    }
    _ = press(allBtn)
    waitRL(0.5)

    var grpBtnOpt: AXUIElement? = nil
    for _ in 0..<5 {
        if let b = findElements(win, matching: { _, _, _, d in d.contains("分组到") }).first {
            grpBtnOpt = b
            break
        }
        waitRL(0.3)
    }
    guard let grpBtn = grpBtnOpt else {
        ensureMainShelf(win)
        throw NSError(domain: "WeReadRotate", code: 6, userInfo: [NSLocalizedDescriptionKey: "未找到「分组到...」按钮"])
    }
    _ = press(grpBtn)
    waitRL(0.7)

    if let histItem = findElements(win, matching: { _, _, _, d in d == archiveGroupName }).first {
        _ = press(histItem)
        waitRL(1.0)
    } else if let newGrpBtn = findElements(win, matching: { _, _, _, d in d == "新建分组" }).first {
        _ = press(newGrpBtn)
        waitRL(0.7)
        if let tf = findElements(win, matching: { _, r, _, d in r == "AXTextField" && d != "搜索书城" }).first {
            AXUIElementSetAttributeValue(tf, kAXFocusedAttribute as CFString, kCFBooleanTrue)
            AXUIElementSetAttributeValue(tf, kAXValueAttribute as CFString, archiveGroupName as CFTypeRef)
            waitRL(0.4)
            if let okBtn = findElements(win, matching: { _, r, _, d in r == "AXButton" && (d == "确 定" || d == "确定") }).first {
                _ = press(okBtn)
                waitRL(1.0)
            }
        }
    } else {
        ensureMainShelf(win)
        throw NSError(domain: "WeReadRotate", code: 7, userInfo: [NSLocalizedDescriptionKey: "分组列表中未找到「\(archiveGroupName)」"])
    }
    ensureMainShelf(win)
    logInfo("已在后台将「\(activeGroupName)」内旧书全部静默归入「\(archiveGroupName)」(isActive=\(app.isActive))")
}

func moveBooksToGroup(_ win: AXUIElement, _ app: NSRunningApplication, groupName: String, keywords: [String], createIfNew: Bool = true) throws {
    syncShelf(win)
    waitRL(0.6)
    var enteredSelect = false
    for _ in 0..<4 {
        if !findElements(win, matching: { _, _, _, d in d == "选择书籍" }).isEmpty {
            enteredSelect = true
            break
        }
        if let selBtn = findElements(win, matching: { _, r, _, d in r == "AXButton" && d == "选择" }).first {
            _ = press(selBtn)
        }
        waitRL(0.6)
    }
    if !enteredSelect {
        throw NSError(domain: "WeReadRotate", code: 4, userInfo: [NSLocalizedDescriptionKey: "未能进入「选择书籍」模式"])
    }

    var selectedCount = 0
    for kw in keywords {
        var matchedBtn = findElements(win, matching: { _, r, _, d in r == "AXButton" && d.contains(kw) }).first
        if matchedBtn == nil {
            var scrolledPages = 0
            for _ in 0..<5 {
                if let anyBook = findElements(win, matching: { _, r, _, d in
                    r == "AXButton" && !d.isEmpty && !["取消","取 消","全选","分组到...","删除","私密阅读","完成","返回"].contains(d)
                }).last {
                    AXUIElementPerformAction(anyBook, "AXScrollDownByPage" as CFString)
                    scrolledPages += 1
                    waitRL(0.6)
                }
                if let found = findElements(win, matching: { _, r, _, d in r == "AXButton" && d.contains(kw) }).first {
                    matchedBtn = found
                    break
                }
            }
            if let btn = matchedBtn {
                _ = press(btn)
                selectedCount += 1
                waitRL(0.45)
            } else {
                logErr("警告：书架前 6 屏未找到匹配「\(kw)」的书籍")
            }
            for _ in 0..<scrolledPages {
                if let topBook = findElements(win, matching: { _, r, _, d in
                    r == "AXButton" && !d.isEmpty && !["取消","取 消","全选","分组到...","删除","私密阅读","完成","返回"].contains(d)
                }).first {
                    AXUIElementPerformAction(topBook, "AXScrollUpByPage" as CFString)
                    waitRL(0.35)
                }
            }
        } else if let btn = matchedBtn {
            _ = press(btn)
            selectedCount += 1
            waitRL(0.45)
        }
    }
    if selectedCount == 0 {
        ensureMainShelf(win)
        throw NSError(domain: "WeReadRotate", code: 5, userInfo: [NSLocalizedDescriptionKey: "未选中任何匹配书籍"])
    }

    var grpBtnOpt: AXUIElement? = nil
    for _ in 0..<5 {
        if let b = findElements(win, matching: { _, _, _, d in d.contains("分组到") }).first {
            grpBtnOpt = b
            break
        }
        waitRL(0.3)
    }
    guard let grpBtn = grpBtnOpt else {
        ensureMainShelf(win)
        throw NSError(domain: "WeReadRotate", code: 6, userInfo: [NSLocalizedDescriptionKey: "未找到「分组到...」按钮"])
    }
    _ = press(grpBtn)
    waitRL(0.7)

    if let existingItem = findElements(win, matching: { _, _, _, d in d == groupName }).first {
        _ = press(existingItem)
        waitRL(1.0)
        logInfo("已在后台将 \(selectedCount) 本书静默移入「\(groupName)」(isActive=\(app.isActive))")
    } else if createIfNew {
        guard let newGrpBtn = findElements(win, matching: { _, _, _, d in d == "新建分组" }).first else {
            ensureMainShelf(win)
            throw NSError(domain: "WeReadRotate", code: 7, userInfo: [NSLocalizedDescriptionKey: "未找到「新建分组」入口"])
        }
        _ = press(newGrpBtn)
        waitRL(0.7)
        guard let tf = findElements(win, matching: { _, r, _, d in r == "AXTextField" && d != "搜索书城" }).first else {
            ensureMainShelf(win)
            throw NSError(domain: "WeReadRotate", code: 8, userInfo: [NSLocalizedDescriptionKey: "未找到分组名输入框"])
        }
        AXUIElementSetAttributeValue(tf, kAXFocusedAttribute as CFString, kCFBooleanTrue)
        AXUIElementSetAttributeValue(tf, kAXValueAttribute as CFString, groupName as CFTypeRef)
        waitRL(0.4)
        guard let okBtn = findElements(win, matching: { _, r, _, d in r == "AXButton" && (d == "确 定" || d == "确定") }).first else {
            ensureMainShelf(win)
            throw NSError(domain: "WeReadRotate", code: 9, userInfo: [NSLocalizedDescriptionKey: "未找到「确 定」按钮"])
        }
        _ = press(okBtn)
        waitRL(1.0)
        logInfo("已在后台新建分组「\(groupName)」并静默移入 \(selectedCount) 本书 (isActive=\(app.isActive))")
    } else {
        ensureMainShelf(win)
        throw NSError(domain: "WeReadRotate", code: 7, userInfo: [NSLocalizedDescriptionKey: "分组列表中未找到「\(groupName)」"])
    }
}

var rawArgs = Array(CommandLine.arguments.dropFirst())
var promptAX = false
var filteredArgs: [String] = []
var idx = 0
while idx < rawArgs.count {
    let a = rawArgs[idx]
    if a == "--out", idx + 1 < rawArgs.count {
        outJsonPath = rawArgs[idx + 1]
        idx += 2
    } else if a == "--active-group", idx + 1 < rawArgs.count {
        activeGroupName = rawArgs[idx + 1]
        idx += 2
    } else if a == "--archive-group", idx + 1 < rawArgs.count {
        archiveGroupName = rawArgs[idx + 1]
        idx += 2
    } else if a == "--prompt-ax" {
        promptAX = true
        idx += 1
    } else if a.hasPrefix("-psn_") {
        idx += 1
    } else {
        filteredArgs.append(a)
        idx += 1
    }
}

guard let cmd = filteredArgs.first else {
    logErr("用法: weread_shelf_rotate [--out /tmp/res.json] [--prompt-ax] <status|check-ax|archive-weekly|move-to-group|rotate|create-group> ...")
    writeResultJson(ok: false, axTrusted: AXIsProcessTrusted())
    exit(1)
}

if promptAX {
    let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
    _ = AXIsProcessTrustedWithOptions(opts)
    waitRL(1.5)
}

let trusted = AXIsProcessTrusted()
if cmd == "check-ax" {
    logInfo("AXIsProcessTrusted=\(trusted)")
    writeResultJson(ok: trusted, axTrusted: trusted)
    exit(trusted ? 0 : 2)
}

if !trusted {
    logErr("未获授 macOS 辅助功能权限（请在系统设置 → 隐私与安全性 → 辅助功能 中开启 WeReadRotator）")
    writeResultJson(ok: false, axTrusted: false)
    exit(2)
}

var exitCode: Int32 = 0
do {
    let (app, win) = try launchSilentlyAndGetWindow()
    switch cmd {
    case "status":
        syncShelf(win)
        logInfo("WeRead PID=\(app.processIdentifier) isActive=\(app.isActive) (纯后台自启零抢占)")
        for el in findElements(win, matching: { _, r, _, d in
            !d.isEmpty && (d.hasSuffix(",分组") || (r == "AXButton" && !["进入书城","书架","导入","选择","默认","更新","进度","推荐值","书名","分类","字数","付费","开始播放","关闭播放器"].contains(d)))
        }).prefix(15) {
            logInfo(" - [\(strAttr(el, kAXRoleAttribute))] \(strAttr(el, kAXDescriptionAttribute))")
        }

    case "archive-weekly":
        try archiveWeeklyToHistory(win, app)

    case "move-to-group":
        guard filteredArgs.count >= 3 else {
            throw NSError(domain: "WeReadRotate", code: 1, userInfo: [NSLocalizedDescriptionKey: "用法: move-to-group <分组名> <书名关键词1> [...]"])
        }
        try moveBooksToGroup(win, app, groupName: filteredArgs[1], keywords: Array(filteredArgs.dropFirst(2)), createIfNew: true)

    case "rotate":
        guard filteredArgs.count >= 2 else {
            throw NSError(domain: "WeReadRotate", code: 1, userInfo: [NSLocalizedDescriptionKey: "用法: rotate <新书关键词1> [...]"])
        }
        try archiveWeeklyToHistory(win, app)
        try moveBooksToGroup(win, app, groupName: activeGroupName, keywords: Array(filteredArgs.dropFirst(1)), createIfNew: true)

    case "create-group":
        guard filteredArgs.count >= 3 else {
            throw NSError(domain: "WeReadRotate", code: 1, userInfo: [NSLocalizedDescriptionKey: "用法: create-group <新分组名> <锚点书名关键词>"])
        }
        try moveBooksToGroup(win, app, groupName: filteredArgs[1], keywords: [filteredArgs[2]], createIfNew: true)

    default:
        throw NSError(domain: "WeReadRotate", code: 1, userInfo: [NSLocalizedDescriptionKey: "未知命令: \(cmd)"])
    }
} catch {
    logErr("执行出错: \(error.localizedDescription)")
    exitCode = 1
}

waitRL(0.8)
quitWeReadCleanly()
logInfo("WeRead.app 已自动关闭退出。")
writeResultJson(ok: exitCode == 0, axTrusted: true)
exit(exitCode)
