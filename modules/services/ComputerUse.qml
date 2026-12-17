pragma Singleton

import QtQuick
import "MonitorGeometry.js" as MonitorGeometry
import Quickshell
import Quickshell.Io
import qs.modules.globals
import qs.config

Singleton {
    id: root

    property string sessionState: "idle"
    readonly property bool sessionActive: sessionState !== "idle"
    property bool userHasControl: false
    property bool hudCollapsed: false
    property bool hudHiddenForCapture: false
    property bool noscreenshare: false
    property bool composerFocused: false
    property bool ydotoolStarted: false
    property string ydotoolSocket: ""
    property string lastAction: ""
    property string taskSummary: ""
    property string hudScreen: ""
    property real hudWidth: 360
    property int workUserIndex: -1
    property real sessionStartedAt: 0
    property bool injectingInput: false
    property bool steerOpen: false
    property bool escArmed: false
    property real lastEscAt: 0
    property var _disabledMice: []
    property string _devicesIntent: ""
    property bool ending: false
    property string localMcpClickLease: ""
    property bool handoffKeys: false
    property int _pointerEpoch: 0
    property string _verifiedFocusAddress: ""
    property var _liveActive: null
    property var _liveMonitors: []
    property bool _restoreSpotlight: true
    property int _pendingUserIndex: -1
    property real _pendingDurationMs: 0
    property bool hudLinger: false
    property bool spotlightReady: false
    readonly property bool hudKeepAlive: sessionActive || hudLinger
    property real waitUntil: 0
    property int waitNonce: 0
    readonly property int waitSecondsLeft: {
        waitNonce;
        if (waitUntil <= 0)
            return 0;
        const left = waitUntil - Date.now();
        if (left <= 0)
            return 0;
        return Math.max(1, Math.ceil(left / 1000));
    }
    readonly property bool waiting: waitSecondsLeft > 0

    signal sessionFinished(var userIndex, var durationMs)
    signal stopRequested
    signal rejectRequested

    property var _actionCb: null
    property var _pendingCapture: null
    property string _focusAddress: ""
    property bool _focusWarp: false
    property int _focusTries: 0
    property int _focusAttempt: 0
    property var _captureMeta: null
    property bool _hideThenCapture: false
    readonly property int focusPollLimit: 8
    readonly property int focusRetryLimit: 1

    readonly property int inset: 24
    readonly property int barReserve: {
        const pos = (Config.bar && Config.bar.position) ? Config.bar.position : "top";
        const pinned = Config.bar && Config.bar.pinnedOnStartup !== false;
        if (!pinned)
            return 0;
        if (pos === "bottom" || pos === "right")
            return 56;
        return 0;
    }
    readonly property int insetRight: inset + ((Config.bar && Config.bar.position === "right") ? barReserve : 0)
    readonly property int insetBottom: inset + ((Config.bar && Config.bar.position === "bottom") ? barReserve : 0)

    function screenList() {
        const out = [];
        const screens = Quickshell.screens;
        for (let i = 0; i < screens.length; i++) {
            const s = screens[i];
            const monitor = AxctlService.monitorFor(s);
            const descriptor = MonitorGeometry.monitorDescriptor(monitor, s);
            descriptor.origin_x = monitor?.x ?? s.x;
            descriptor.origin_y = monitor?.y ?? s.y;
            descriptor.width = s.width;
            descriptor.height = s.height;
            out.push(descriptor);
        }
        return out;
    }

    function pickScreen(name) {
        const screens = screenList();
        if (name) {
            for (let i = 0; i < screens.length; i++) {
                if (screens[i].name === name)
                    return screens[i];
            }
        }
        const focused = AxctlService.focusedMonitor;
        if (focused && focused.name) {
            for (let i = 0; i < screens.length; i++) {
                if (screens[i].name === focused.name)
                    return screens[i];
            }
        }
        return screens.length ? screens[0] : null;
    }

    function windowPayload(c) {
        if (!c)
            return null;
        const addr = c.address || "";
        const pid = c.pid || 0;
        return {
            address: addr,
            title: c.title || "",
            class: c.class || c.class_name || "",
            class_name: c.class || c.class_name || "",
            focused: !!c.is_focused,
            at: c.at || [0, 0],
            size: c.size || [0, 0],
            workspace: c.workspace || {},
            monitor: c.monitor,
            floating: !!c.floating,
            fullscreen: !!c.fullscreen,
            xwayland: !!c.xwayland,
            pid: pid || 0
        };
    }

    function windowsPayload() {
        const clients = AxctlService.clients.values || [];
        const focusedAddr = AxctlService.focusedClient ? AxctlService.focusedClient.address : "";
        return clients.map(c => {
            const payload = root.windowPayload(c);
            if (focusedAddr && payload && payload.address === focusedAddr)
                payload.focused = true;
            return payload;
        });
    }

    function findWindow(args) {
        args = args || {};
        const windows = root.windowsPayload();
        const address = String(args.address || args.window_id || "").trim();
        if (address) {
            for (let i = 0; i < windows.length; i++) {
                if (root.addressesEqual(windows[i].address, address))
                    return windows[i];
            }
            return null;
        }
        if (args.pid !== undefined && args.pid !== null && args.pid !== "") {
            const hits = windows.filter(w => String(w.pid) === String(args.pid));
            return hits.length === 1 ? hits[0] : null;
        }
        const cls = String(args.class || args.app_id || args.wm_class || "").toLowerCase().trim();
        if (cls) {
            for (let i = 0; i < windows.length; i++) {
                if (String(windows[i].class || "").toLowerCase() === cls)
                    return windows[i];
            }
        }
        const title = String(args.title || args.window_title || "").toLowerCase().trim();
        if (title) {
            for (let i = 0; i < windows.length; i++) {
                if (String(windows[i].title || "").toLowerCase().indexOf(title) !== -1)
                    return windows[i];
            }
        }
        return null;
    }

    function sessionSnapshot() {
        const focused = root.windowPayload(AxctlService.focusedClient);
        return {
            locked: !!GlobalStates.lockscreenVisible,
            noscreenshare: root.noscreenshare,
            ydotool_socket: root.ydotoolSocket,
            screens: root.screenList(),
            focused_window: focused,
            windows: root.windowsPayload()
        };
    }

    function applyNoscreenshare() {
        Quickshell.execDetached(["hyprctl", "keyword", "layerrule", "no_screen_share,ambxst\\+:computer-use"]);
        root.noscreenshare = false;
    }

    function setWorkspaceFollowSuppressed(on) {
        AxctlService.suppressActivatedWorkspaceFollow = !!on;
    }

    function ensureYdotoold() {
        if (root.ydotoolStarted || ydoProc.running || ydoProbeProc.running)
            return;
        ydoProbeProc.running = true;
    }

    function ensureAtSpi() {
        if (atspiProc.running)
            return;
        atspiProc.command = ["sh", "-c", "for p in at-spi-bus-launcher /usr/libexec/at-spi-bus-launcher /usr/lib/at-spi-bus-launcher /usr/lib/at-spi2-core/at-spi-bus-launcher; do if command -v \"$p\" >/dev/null 2>&1; then exec \"$(command -v \"$p\")\" --launch-immediately; fi; if [ -x \"$p\" ]; then exec \"$p\" --launch-immediately; fi; done; exit 1"];
        atspiProc.running = true;
    }

    function luaQuote(value) {
        return '"' + String(value || "").replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"';
    }

    function setPointerDeviceEnabled(name, on) {
        const n = String(name || "").trim();
        if (!n)
            return;
        Quickshell.execDetached(["hyprctl", "eval", "hl.device({ name = " + root.luaQuote(n) + ", enabled = " + (on ? "true" : "false") + " })"]);
        Quickshell.execDetached(["hyprctl", "keyword", "device[" + n + "]:enabled", on ? "true" : "false"]);
    }

    function lockPointer() {
        if (root.ending || root.userHasControl)
            return;
        if (root.sessionState === "approvalWait" || root.sessionState === "grantedIdle" || root.sessionState === "idle" || root.sessionState === "userControl")
            return;
        root._devicesIntent = "lock";
        root._pointerEpoch += 1;
        devicesProc.epoch = root._pointerEpoch;
        root.restartDevicesProc();
    }

    function unlockPointer() {
        root.releaseCursorLock();
    }

    function releaseCursorLock() {
        root._devicesIntent = "unlock";
        root._pointerEpoch += 1;
        devicesProc.epoch = root._pointerEpoch;
        const names = root._disabledMice || [];
        for (let i = 0; i < names.length; i++)
            root.setPointerDeviceEnabled(names[i], true);
        root.persistDisabledMice([]);
        Quickshell.execDetached(["hyprctl", "keyword", "cursor:no_warps", "false"]);
        root.restartDevicesProc();
    }

    function formatWorkedDuration(ms) {
        const n = Math.max(0, Number(ms) || 0);
        if (n < 60000)
            return Math.max(1, Math.round(n / 1000)) + "s";
        if (n < 3600000)
            return Math.max(1, Math.round(n / 60000)) + "m";
        return Math.max(1, Math.round(n / 3600000)) + "h";
    }

    function begin(summary) {
        if (root.localMcpClickLease)
            return { error: "a local MCP click is at its dispatch boundary" };
        if (GlobalStates.lockscreenVisible)
            return Object.assign({ error: "computer use is blocked while the session is locked" }, root.sessionSnapshot());
        if (root.ending)
            root.completeEnd();
        root.hudLinger = false;
        root.spotlightReady = false;
        hudLingerTimer.stop();
        if (!root.sessionActive)
            root.sessionStartedAt = Date.now();
        root.taskSummary = summary || "";
        root.lastAction = "session started";
        root.userHasControl = false;
        root.hudCollapsed = false;
        root.hudHiddenForCapture = false;
        root.composerFocused = false;
        root.hudScreen = Visibilities.lastFocusedScreen || (root.pickScreen("") ? root.pickScreen("").name : "");
        root.applyNoscreenshare();
        root.setWorkspaceFollowSuppressed(true);
        root.ensureYdotoold();
        root.ensureAtSpi();
        root.injectingInput = false;
        root.steerOpen = false;
        root.escArmed = false;
        root.handoffKeys = false;
        root._verifiedFocusAddress = "";
        root.lastEscAt = 0;
        root.clearWait();
        if (!root.sessionActive)
            root.lockPointer();
        root.sessionState = "agentDriving";
        if (Visibilities.currentActiveModule !== "assistant")
            Visibilities.setActiveModule("assistant");
        return root.sessionSnapshot();
    }

    function end(opts) {
        const restore = !opts || opts.restoreSpotlight !== false;
        const immediate = !!(opts && opts.immediate) || !restore;
        root.releaseCursorLock();
        if (root.ending) {
            if (immediate)
                root.completeEnd();
            return;
        }
        if (!root.sessionActive) {
            if (restore && Visibilities.currentActiveModule !== "assistant")
                Visibilities.setActiveModule("assistant");
            return;
        }
        root.ending = true;
        root.handoffKeys = false;
        root._restoreSpotlight = restore;
        root._pendingUserIndex = root.workUserIndex;
        root._pendingDurationMs = root.sessionStartedAt ? (Date.now() - root.sessionStartedAt) : 0;
        root.injectingInput = false;
        root.steerOpen = false;
        root.escArmed = false;
        root.clearWait();
        injectWatchdog.stop();
        captureWatchdog.stop();
        escArmTimer.stop();
        waitTickTimer.stop();
        focusTimer.stop();
        if (focusVerifyProc.running)
            focusVerifyProc.running = false;
        root.refocusVerifiedTarget();
        root.setWorkspaceFollowSuppressed(false);
        root.sessionFinished(root._pendingUserIndex, root._pendingDurationMs);
        if (immediate)
            root.completeEnd();
        else
            endWatchdog.restart();
    }

    function completeEnd() {
        if (!root.ending)
            return;
        const restore = root._restoreSpotlight;
        endWatchdog.stop();
        root.ending = false;
        root.sessionState = "idle";
        root.spotlightReady = false;
        root.userHasControl = false;
        root.composerFocused = false;
        root.hudHiddenForCapture = false;
        root.hudCollapsed = false;
        root.lastAction = "";
        root.taskSummary = "";
        root.workUserIndex = -1;
        root.sessionStartedAt = 0;
        root.injectingInput = false;
        root.steerOpen = false;
        root.escArmed = false;
        root.handoffKeys = false;
        root.clearWait();
        root.releaseCursorLock();
        root._pendingUserIndex = -1;
        root._pendingDurationMs = 0;
        root.setWorkspaceFollowSuppressed(false);
        root.hudLinger = true;
        hudLingerTimer.restart();
        if (restore && Visibilities.currentActiveModule !== "assistant")
            Visibilities.setActiveModule("assistant");
    }

    function stop() {
        root.end({ restoreSpotlight: true });
    }

    function markAgentIdle() {
        if (!root.sessionActive || root.userHasControl || root.ending)
            return;
        root.sessionState = "grantedIdle";
        root.unlockPointer();
    }

    function markAgentDriving() {
        if (!root.sessionActive || root.userHasControl || root.ending)
            return;
        root.sessionState = "agentDriving";
        root.lockPointer();
    }

    function takeControl() {
        if (!root.sessionActive)
            return;
        root.userHasControl = true;
        root.composerFocused = false;
        root.steerOpen = false;
        root.injectingInput = false;
        root.sessionState = "userControl";
        root.lastAction = "user has control";
        root.unlockPointer();
    }

    function handBack() {
        if (!root.sessionActive)
            return;
        root.userHasControl = false;
        root.sessionState = "agentDriving";
        root.lastAction = "agent driving";
        root.lockPointer();
        root.syncFromChat(false);
    }

    function syncFromChat(approvalPending) {
        if (!root.sessionActive)
            return;
        if (approvalPending) {
            root.sessionState = "approvalWait";
            root.unlockPointer();
            return;
        }
        if (root.userHasControl) {
            root.sessionState = "userControl";
            return;
        }
        root.sessionState = "agentDriving";
        root.lockPointer();
    }

    function startWait(ms) {
        const n = Math.max(0, Math.min(30000, Math.round(Number(ms) || 0)));
        if (n <= 0) {
            root.clearWait();
            return;
        }
        const until = Date.now() + n;
        if (root.waitUntil > Date.now() && Math.abs(until - root.waitUntil) < 500)
            return;
        root.waitUntil = until;
        root.waitNonce++;
        waitTickTimer.restart();
    }

    function clearWait() {
        if (root.waitUntil === 0)
            return;
        root.waitUntil = 0;
        root.waitNonce++;
        waitTickTimer.stop();
    }

    function armEscExit() {
        root.escArmed = true;
        escArmTimer.restart();
    }

    function handleEscape() {
        if (!root.sessionActive || root.userHasControl)
            return;
        const now = Date.now();
        if (now - root.lastEscAt < 80)
            return;
        root.lastEscAt = now;
        if (root.sessionState === "approvalWait") {
            root.rejectRequested();
            return;
        }
        if (root.steerOpen) {
            root.steerOpen = false;
            root.composerFocused = false;
            root.armEscExit();
            return;
        }
        if (root.escArmed) {
            root.escArmed = false;
            escArmTimer.stop();
            root.releaseCursorLock();
            root.stopRequested();
            return;
        }
        root.armEscExit();
    }

    function gate(action, summary, localMcpGrant, reserveLocalMcpClick) {
        if (localMcpGrant) {
            if (action !== "click" || localMcpGrant.type !== "local_mcp.click.v1"
                    || typeof localMcpGrant.grantId !== "string"
                    || !/^[0-9a-f]{32}$/.test(localMcpGrant.grantId)
                    || typeof localMcpGrant.sessionId !== "string" || !localMcpGrant.sessionId
                    || !Number.isInteger(localMcpGrant.generation) || localMcpGrant.generation <= 0
                    || typeof localMcpGrant.target !== "string"
                    || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(localMcpGrant.target)
                    || !Number.isInteger(localMcpGrant.targetRevision) || localMcpGrant.targetRevision <= 0
                    || typeof localMcpGrant.captureId !== "string"
                    || !/^[0-9a-f]{32}$/.test(localMcpGrant.captureId)
                    || !Number.isInteger(localMcpGrant.x) || localMcpGrant.x < 0 || localMcpGrant.x >= 8192
                    || !Number.isInteger(localMcpGrant.y) || localMcpGrant.y < 0 || localMcpGrant.y >= 8192
                    || !Number.isFinite(localMcpGrant.expiresAt) || Date.now() >= localMcpGrant.expiresAt)
                return { allowed: false, error: "invalid or expired local click grant" };
            if (GlobalStates.lockscreenVisible || root.ending || root.sessionActive
                    || root.userHasControl || root.composerFocused || root.steerOpen)
                return { allowed: false, error: "computer use or user control is active" };
            if (root.localMcpClickLease && root.localMcpClickLease !== localMcpGrant.grantId)
                return { allowed: false, error: "another local click is at its dispatch boundary" };
            if (reserveLocalMcpClick === true)
                root.localMcpClickLease = localMcpGrant.grantId;
            return { allowed: true };
        }
        if (GlobalStates.lockscreenVisible)
            return { locked: true, error: "computer use is blocked while the session is locked" };
        if (root.ending)
            return { error: "computer use session is ending" };
        if (!root.sessionActive)
            return { error: "computer use session is not active" };
        if (root.sessionState === "grantedIdle" && action && action !== "screenshot" && action !== "snapshot" && action !== "cursor" && action !== "wait")
            root.markAgentDriving();
        if (summary)
            root.lastAction = String(summary);
        else if (action)
            root.lastAction = String(action);
        return {
            locked: false,
            user_control: root.userHasControl,
            session_state: root.sessionState,
            composer_focused: root.composerFocused,
            steer_open: root.steerOpen
        };
    }

    function gateLocalMcpClick(grant, reserve) {
        return root.gate("click", "", grant, reserve === true);
    }

    function releaseLocalMcpClick(grantId) {
        if (typeof grantId !== "string" || root.localMcpClickLease !== grantId)
            return false;
        root.localMcpClickLease = "";
        return true;
    }

    function handleSession(args) {
        const op = (args && args.op) || "";
        if (op === "begin")
            return root.begin((args && args.task_summary) || "");
        if (op === "end") {
            root.end({ restoreSpotlight: true });
            return { ok: true };
        }
        if (op === "gate")
            return root.gate((args && args.action) || "", (args && args.summary) || "");
        if (op === "inject_begin") {
            root.injectingInput = true;
            root.handoffKeys = true;
            injectWatchdog.restart();
            return { ok: true };
        }
        if (op === "inject_end") {
            root.injectingInput = false;
            root.handoffKeys = false;
            injectWatchdog.stop();
            return { ok: true };
        }
        if (op === "wait_begin") {
            root.startWait(args.ms || args.wait_ms || 0);
            return { ok: true, wait_seconds: root.waitSecondsLeft };
        }
        if (op === "wait_end") {
            root.clearWait();
            return { ok: true };
        }
        return { error: "unknown computer_use_session op" };
    }

    function recoverPointers() {
        if (!recoverProc.running)
            recoverProc.running = true;
    }

    function persistDisabledMice(names) {
        root._disabledMice = names || [];
        const path = (Quickshell.env("XDG_RUNTIME_DIR") || "/tmp") + "/ambxst+_cu_pointers";
        if (!root._disabledMice.length) {
            Quickshell.execDetached(["rm", "-f", path]);
            return;
        }
        Quickshell.execDetached(["sh", "-c", "umask 077; printf %s " + root.shellQuote(root._disabledMice.join("
") + "
") + " > " + root.shellQuote(path)]);
    }

    function shellQuote(value) {
        return "'" + String(value || "").replace(/'/g, "'\\''") + "'";
    }

    function restartDevicesProc() {
        if (devicesProc.running)
            devicesProc.running = false;
        devicesProc.running = true;
    }

    function isVirtualPointerName(name) {
        return /ydotool|ydotoold|virtual|uinput/i.test(String(name || ""));
    }

    function isKeyboardDeviceName(name) {
        return /keyboard|\bkbd\b/.test(String(name || "").toLowerCase());
    }

    function sharesKeyboardName(name, keyboardNames) {
        const n = String(name || "").toLowerCase();
        if (!n)
            return false;
        const list = keyboardNames || [];
        for (let i = 0; i < list.length; i++) {
            const k = String(list[i] || "").toLowerCase();
            if (!k || root.isVirtualPointerName(k))
                continue;
            if (n === k || n.indexOf(k) === 0)
                return true;
        }
        return false;
    }

    function shouldDisablePointer(name, keyboardNames) {
        if (!name || root.isVirtualPointerName(name))
            return false;
        if (root.isKeyboardDeviceName(name))
            return false;
        if (root.sharesKeyboardName(name, keyboardNames))
            return false;
        return true;
    }

    function pointerNamesFromDevices(data) {
        const groups = [(data && data.mice) || [], (data && data.touchpads) || [], (data && data.touch) || [], (data && data.tablets) || []];
        const names = [];
        const seen = {};
        for (let g = 0; g < groups.length; g++) {
            const list = groups[g] || [];
            for (let i = 0; i < list.length; i++) {
                const name = String(list[i].name || "").trim();
                if (!name || seen[name] || root.isVirtualPointerName(name))
                    continue;
                seen[name] = true;
                names.push(name);
            }
        }
        return names;
    }

    function keyboardNamesFromDevices(data) {
        const list = (data && data.keyboards) || [];
        const names = [];
        for (let i = 0; i < list.length; i++) {
            const name = String(list[i].name || "").trim();
            if (name)
                names.push(name);
        }
        return names;
    }

    function handleAction(args, cb) {
        const done = result => Qt.callLater(() => {
            if (cb)
                cb(result || {});
        });
        args = args || {};
        const action = args.action || "";
        if (root.ending || !root.sessionActive) {
            done({ error: "computer use session is not active" });
            return;
        }
        if (action === "screenshot") {
            root.captureScreenshot(args, done);
            return;
        }
        if (action === "focus") {
            root.focusWindow(args, args.warp === true || args.warp === "true", done);
            return;
        }
        if (action === "move_window") {
            root.moveOrResize(args, "move", done);
            return;
        }
        if (action === "resize_window") {
            root.moveOrResize(args, "resize", done);
            return;
        }
        if (action === "cursor") {
            root.readCursor(done);
            return;
        }
        done({ error: "unknown use_computer action: " + action });
    }

    function workspaceIdOf(value) {
        if (value === undefined || value === null)
            return 0;
        if (typeof value === "object")
            return AxctlService.parseWorkspaceId(value.id, value.name, value.workspace_id);
        return AxctlService.parseWorkspaceId(value);
    }

    function canonicalAddress(value) {
        let t = String(value || "").trim();
        if (!t)
            return "";
        if (t.toLowerCase().indexOf("address:") === 0)
            t = t.slice(8).trim();
        let lower = t.toLowerCase();
        while (lower.indexOf("0x0x") === 0) {
            t = "0x" + t.slice(4);
            lower = t.toLowerCase();
        }
        if (lower.indexOf("0x") !== 0 && /^[0-9a-f]+$/.test(lower))
            t = "0x" + t;
        return t.toLowerCase();
    }

    function addressesEqual(a, b) {
        const left = root.canonicalAddress(a);
        return !!left && left === root.canonicalAddress(b);
    }

    function parseFocusVerify(text) {
        const parts = String(text || "").split("__AX_SPLIT__");
        let active = {};
        let monitors = [];
        try {
            active = JSON.parse((parts[0] || "").trim() || "{}");
        } catch (e) {
            active = {};
        }
        try {
            monitors = JSON.parse((parts[1] || "").trim() || "[]");
        } catch (e2) {
            monitors = [];
        }
        if (!Array.isArray(monitors))
            monitors = [];
        return { active: active, monitors: monitors };
    }

    function liveFocusMatches(address, active, monitors) {
        if (!active || typeof active !== "object")
            return false;
        const got = active.address || active.window_id || "";
        if (!got || !root.addressesEqual(address, got))
            return false;
        if (!Array.isArray(monitors))
            return false;
        const win = root.findWindow({ address: address });
        const winWs = root.workspaceIdOf(win ? win.workspace : (active.workspace || null));
        const winName = win && win.workspace && win.workspace.name ? String(win.workspace.name) : String((active.workspace && (active.workspace.name || active.workspace.id)) || "");
        const monId = (win && win.monitor !== undefined && win.monitor !== null) ? win.monitor : active.monitor;
        let mon = null;
        for (let i = 0; i < monitors.length; i++) {
            if (String(monitors[i].id) === String(monId) || monitors[i].name === monId) {
                mon = monitors[i];
                break;
            }
        }
        if (!mon && monitors.length)
            mon = monitors.find(m => m.focused) || monitors[0];
        if (!mon)
            return false;
        const aw = mon.activeWorkspace || {};
        const shownWs = root.workspaceIdOf(aw);
        const shownName = String(aw.name || aw.id || "");
        if (winWs > 0 && shownWs > 0 && winWs !== shownWs)
            return false;
        if (!(winWs > 0 && shownWs > 0) && winName && shownName && winName !== shownName)
            return false;
        return true;
    }

    function focusConfirmed(address) {
        return root.liveFocusMatches(address, root._liveActive, root._liveMonitors);
    }

    function focusFailure(address) {
        const intended = root.findWindow({ address: address });
        const active = root._liveActive && root._liveActive.address ? root._liveActive : root.windowPayload(AxctlService.focusedClient);
        const want = intended ? (intended.title || intended.class || address) : (address || "target window");
        let msg = "could not confirm keyboard focus on " + want + " (address " + (address || "?") + ")";
        if (active && active.address)
            msg += "; activewindow is " + (active.title || active.class || "unknown") + " (address " + active.address + ")";
        else
            msg += "; activewindow did not match";
        msg += ". Do not retry with hyprctl; focus handoff failed.";
        return {
            error: msg,
            verified: false,
            address: address || "",
            focused_window: active
        };
    }

    function captureScreenshot(args, cb) {
        const win = root.findWindow(args);
        const fullScreen = !!args.full_screen;
        const explicitGeometry = !!(args.geometry);
        const raiseWindow = args.raise_window !== false && args.raise_window !== "false";
        const needsFocus = !!(win && win.address && !fullScreen && !explicitGeometry);
        if (needsFocus && (raiseWindow || !root.focusConfirmed(win.address))) {
            root._pendingCapture = { args: args, cb: cb, address: win.address };
            root.focusWindow({ address: win.address }, true, result => {
                if (result && (result.error || result.verified === false)) {
                    root._pendingCapture = null;
                    cb(result.error ? result : root.focusFailure(win.address));
                    return;
                }
                raiseTimer.restart();
            });
            return;
        }
        root._runCapture(args, win, cb);
    }

    function _runCapture(args, win, cb) {
        const screens = root.screenList();
        const fullScreen = !!args.full_screen;
        const explicitGeometry = !!(args.geometry);
        const mustVerify = !!(win && win.address && !fullScreen && !explicitGeometry);
        const verified = !mustVerify || root.focusConfirmed(win.address);
        if (mustVerify && !verified) {
            cb(root.focusFailure(win.address));
            return;
        }
        let mon = root.pickScreen(args.monitor || args.target || "");
        if (win && !fullScreen) {
            const at = win.at || [0, 0];
            for (let i = 0; i < screens.length; i++) {
                const s = screens[i];
                if (at[0] >= s.origin_x && at[0] < s.origin_x + s.width && at[1] >= s.origin_y && at[1] < s.origin_y + s.height) {
                    mon = s;
                    break;
                }
            }
        }
        if (!mon) {
            cb({ error: "no monitor available for screenshot" });
            return;
        }
        const opts = {
            includeCursor: args.include_cursor !== false && args.include_cursor !== "false",
            fullScreen: fullScreen,
            monitor: fullScreen ? "" : (mon ? mon.name : ""),
            origin_x: fullScreen ? Math.min(...screens.map(s => s.origin_x)) : mon.origin_x,
            origin_y: fullScreen ? Math.min(...screens.map(s => s.origin_y)) : mon.origin_y,
            monitor_scale: fullScreen ? 1 : mon.scale,
            capture_width: fullScreen ? 0 : mon.captureWidth,
            capture_height: fullScreen ? 0 : mon.captureHeight,
            window_title: win ? (win.title || "") : ""
        };
        if (win && !fullScreen) {
            const at = win.at || [0, 0];
            const size = win.size || [0, 0];
            const crop = MonitorGeometry.cropRect(at[0], at[1], size[0], size[1], mon, mon.origin_x, mon.origin_y);
            opts.window_off_screen = !crop;
            if (crop) {
                opts.cropX = crop.x;
                opts.cropY = crop.y;
                opts.cropW = crop.width;
                opts.cropH = crop.height;
                opts.cropped_to_window = true;
            }
        }
        root._actionCb = cb;
        root.hudHiddenForCapture = true;
        root._captureMeta = {
            address: win ? (win.address || "") : "",
            verified: verified,
            window_title: win ? (win.title || "") : "",
            workspace: win ? (win.workspace || {}) : {}
        };
        root._pendingCapture = { opts: opts, cb: cb };
        hideTimer.restart();
    }

    function dispatchFocus(address) {
        const win = root.findWindow({ address: address });
        const monitors = AxctlService.monitors.values || [];
        const fmon = AxctlService.focusedMonitor;
        const parts = [];
        if (win) {
            const mon = monitors.find(m => String(m.id ?? "") === String(win.monitor ?? ""));
            if (mon && fmon && String(mon.id) !== String(fmon.id))
                parts.push("dispatch focusmonitor " + mon.id);
            const wsName = win.workspace && win.workspace.name ? String(win.workspace.name) : "";
            const wsId = root.workspaceIdOf(win.workspace);
            const activeWs = mon && mon.activeWorkspace ? root.workspaceIdOf(mon.activeWorkspace) : 0;
            const activeName = mon && mon.activeWorkspace ? String(mon.activeWorkspace.name || mon.activeWorkspace.id || "") : "";
            if (wsName.indexOf("special") === 0) {
                if (activeName.indexOf("special") !== 0)
                    parts.push("dispatch togglespecialworkspace " + wsName.replace(/^special:?/, ""));
            } else if (wsId > 0 && wsId !== activeWs) {
                parts.push("dispatch workspace " + wsId);
            } else if (wsName && activeName && wsName !== activeName && !(wsId > 0)) {
                parts.push("dispatch workspace " + wsName);
            }
        }
        const canon = root.canonicalAddress(address);
        if (canon)
            parts.push("dispatch focuswindow address:" + canon);
        parts.push("dispatch bringactivetotop");
        if (root._focusWarp && win && win.at && win.size) {
            const cx = Math.round(Number(win.at[0] || 0) + Number(win.size[0] || 0) / 2);
            const cy = Math.round(Number(win.at[1] || 0) + Number(win.size[1] || 0) / 2);
            parts.push("dispatch movecursor " + cx + " " + cy);
        }
        if (parts.length)
            Quickshell.execDetached(["hyprctl", "--batch", parts.join("; ")]);
    }

    function refocusVerifiedTarget() {
        const addr = root._verifiedFocusAddress || root._focusAddress;
        if (!addr)
            return;
        const canon = root.canonicalAddress(addr);
        AxctlService.savedFocusAddress = addr;
        const parts = [];
        if (canon)
            parts.push("dispatch focuswindow address:" + canon);
        parts.push("dispatch bringactivetotop");
        Quickshell.execDetached(["hyprctl", "--batch", parts.join("; ")]);
    }

    function finishFocus(ok) {
        focusTimer.stop();
        if (focusVerifyProc.running)
            focusVerifyProc.running = false;
        root.handoffKeys = false;
        if (!root._focusWarp)
            Quickshell.execDetached(["hyprctl", "keyword", "cursor:no_warps", "false"]);
        const cb = root._actionCb;
        root._actionCb = null;
        const address = root._focusAddress;
        if (ok)
            root._verifiedFocusAddress = address;
        if (!cb)
            return;
        if (ok) {
            const intended = root.findWindow({ address: address });
            cb({
                ok: true,
                address: address,
                verified: true,
                title: intended ? (intended.title || "") : "",
                class: intended ? (intended.class || "") : "",
                workspace: intended ? (intended.workspace || {}) : {},
                focused_window: intended
            });
            return;
        }
        cb(root.focusFailure(address));
    }

    function consumeFocusVerify(text) {
        if (!root._actionCb)
            return;
        const parsed = root.parseFocusVerify(text);
        root._liveActive = parsed.active;
        root._liveMonitors = parsed.monitors;
        if (root.liveFocusMatches(root._focusAddress, parsed.active, parsed.monitors)) {
            root.finishFocus(true);
            return;
        }
        if (root._focusTries < root.focusPollLimit)
            return;
        if (root._focusAttempt < root.focusRetryLimit) {
            root._focusAttempt += 1;
            root._focusTries = 0;
            root.dispatchFocus(root._focusAddress);
            return;
        }
        root.finishFocus(false);
    }

    function focusWindow(args, warp, cb) {
        const win = root.findWindow(args);
        if (!win || !win.address) {
            cb({ error: "window not found" });
            return;
        }
        focusTimer.stop();
        if (focusVerifyProc.running)
            focusVerifyProc.running = false;
        root._focusAddress = win.address;
        root._focusWarp = !!warp;
        root._actionCb = cb;
        root._focusTries = 0;
        root._focusAttempt = 0;
        root._liveActive = null;
        root._liveMonitors = [];
        root.handoffKeys = true;
        if (!warp)
            Quickshell.execDetached(["hyprctl", "keyword", "cursor:no_warps", "true"]);
        root.dispatchFocus(win.address);
        focusTimer.restart();
    }

    function moveOrResize(args, kind, cb) {
        const win = root.findWindow(args);
        if (!win || !win.address) {
            cb({ error: "window not found" });
            return;
        }
        if (kind === "move") {
            const x = Math.round(Number(args.x || 0));
            const y = Math.round(Number(args.y || 0));
            AxctlService.dispatch("movewindowpixel exact " + x + " " + y + ", address:" + win.address);
        } else {
            const w = Math.round(Number(args.width || win.size[0] || 0));
            const h = Math.round(Number(args.height || win.size[1] || 0));
            AxctlService.dispatch("resizewindowpixel exact " + w + " " + h + ", address:" + win.address);
        }
        cb({ ok: true, address: win.address });
    }

    function parseCursorText(text) {
        const raw = String(text || "").trim();
        if (raw.charAt(0) === "{") {
            try {
                const obj = JSON.parse(raw);
                return { x: Number(obj.x) || 0, y: Number(obj.y) || 0, raw: raw };
            } catch (e) {
            }
        }
        const parts = raw.split(",");
        const x = parseInt(parts[0], 10);
        const y = parseInt(parts[1], 10);
        return { x: isNaN(x) ? 0 : x, y: isNaN(y) ? 0 : y, raw: raw };
    }

    function readCursor(cb) {
        root._actionCb = cb;
        cursorProc.running = true;
    }

    Process {
        id: ydoProc
        running: false
    }

    Process {
        id: atspiProc
        running: false
    }

    Component.onCompleted: {
        root.recoverPointers();
    }

    Process {
        id: devicesProc
        running: false
        property int epoch: 0
        command: ["hyprctl", "devices", "-j"]
        stdout: StdioCollector {}
        onExited: () => {
            Qt.callLater(() => {
                const epoch = devicesProc.epoch;
                let data = {};
                try {
                    data = JSON.parse((devicesProc.stdout && devicesProc.stdout.text) || "{}");
                } catch (e) {
                    return;
                }
                const pointers = root.pointerNamesFromDevices(data);
                const keyboards = root.keyboardNamesFromDevices(data);
                if (epoch !== root._pointerEpoch)
                    return;
                if (root._devicesIntent === "unlock" || root.ending || root.sessionState === "idle") {
                    for (let i = 0; i < pointers.length; i++)
                        root.setPointerDeviceEnabled(pointers[i], true);
                    root.persistDisabledMice([]);
                    return;
                }
                if (root._devicesIntent === "lock") {
                    if (root.ending || root.userHasControl || !root.sessionActive)
                        return;
                    if (root.sessionState === "approvalWait" || root.sessionState === "grantedIdle" || root.sessionState === "userControl" || root.sessionState === "idle")
                        return;
                    const names = [];
                    for (let i = 0; i < pointers.length; i++) {
                        const name = pointers[i];
                        if (!root.shouldDisablePointer(name, keyboards))
                            continue;
                        names.push(name);
                        root.setPointerDeviceEnabled(name, false);
                    }
                    root.persistDisabledMice(names);
                    return;
                }
            });
        }
    }

    Process {
        id: recoverProc
        running: false
        command: ["sh", "-c", "p=\"${XDG_RUNTIME_DIR:-/tmp}/ambxst+_cu_pointers\"; if [ -f \"$p\" ]; then cat \"$p\"; rm -f \"$p\"; fi"]
        stdout: StdioCollector {}
        onExited: () => {
            Qt.callLater(() => {
                const text = (recoverProc.stdout && recoverProc.stdout.text) || "";
                const names = text.split("
");
                for (let i = 0; i < names.length; i++) {
                    const name = String(names[i] || "").trim();
                    if (name)
                        root.setPointerDeviceEnabled(name, true);
                }
            });
        }
    }

    Process {
        id: ydoProbeProc
        running: false
        command: ["sh", "-c", "for s in \"${YDOTOOL_SOCKET}\" \"${XDG_RUNTIME_DIR:-/tmp}/.ydotool_socket\" \"${XDG_RUNTIME_DIR:-/tmp}/ydotoold/socket\" /run/ydotoold/socket /tmp/.ydotool_socket; do [ -S \"$s\" ] && printf '%s' \"$s\" && exit 0; done; exit 1"]
        stdout: StdioCollector {}
        onExited: code => {
            const found = ((ydoProbeProc.stdout && ydoProbeProc.stdout.text) || "").trim();
            if (code === 0 && found) {
                root.ydotoolSocket = found;
                root.ydotoolStarted = true;
                return;
            }
            const runtime = Quickshell.env("XDG_RUNTIME_DIR") || "/tmp";
            const sock = runtime + "/.ydotool_socket";
            root.ydotoolSocket = sock;
            ydoProc.command = ["ydotoold", "--socket", sock];
            ydoProc.running = true;
            ydoWaitTimer.tries = 0;
            ydoWaitTimer.restart();
        }
    }

    Timer {
        id: ydoWaitTimer
        interval: 120
        repeat: true
        property int tries: 0
        onTriggered: {
            tries += 1;
            ydoReadyProc.running = true;
            if (tries >= 25)
                ydoWaitTimer.stop();
        }
    }

    Process {
        id: ydoReadyProc
        running: false
        command: ["sh", "-c", "sock=\"" + root.ydotoolSocket + "\"; [ -n \"$sock\" ] && [ -S \"$sock\" ]"]
        onExited: code => {
            if (code === 0) {
                root.ydotoolStarted = true;
                ydoWaitTimer.stop();
            }
        }
    }

    Process {
        id: cursorProc
        command: ["axctl", "system", "get-cursor-position"]
        stdout: StdioCollector {}
        onExited: () => {
            const cb = root._actionCb;
            root._actionCb = null;
            const parsed = root.parseCursorText((cursorProc.stdout && cursorProc.stdout.text) || "");
            if (cb)
                cb(parsed);
        }
    }

    Timer {
        id: hideTimer
        interval: 50
        repeat: false
        onTriggered: {
            const pending = root._pendingCapture;
            root._pendingCapture = null;
            if (pending && pending.opts)
                Screenshot.captureSilent(pending.opts);
        }
    }

    Timer {
        id: injectWatchdog
        interval: 15000
        repeat: false
        onTriggered: root.injectingInput = false
    }

    Timer {
        id: waitTickTimer
        interval: 200
        repeat: true
        onTriggered: {
            root.waitNonce++;
            if (root.waitUntil <= 0 || Date.now() >= root.waitUntil)
                root.clearWait();
        }
    }

    Timer {
        id: captureWatchdog
        interval: 8000
        repeat: false
        onTriggered: root.hudHiddenForCapture = false
    }

    Timer {
        id: escArmTimer
        interval: 1500
        repeat: false
        onTriggered: root.escArmed = false
    }

    Timer {
        id: endWatchdog
        interval: 400
        repeat: false
        onTriggered: root.completeEnd()
    }

    Timer {
        id: hudLingerTimer
        interval: Math.max(180, Config.animDuration || 300)
        repeat: false
        onTriggered: root.hudLinger = false
    }

    onHudHiddenForCaptureChanged: {
        if (root.hudHiddenForCapture)
            captureWatchdog.restart();
        else
            captureWatchdog.stop();
    }

    onInjectingInputChanged: {
        if (root.injectingInput)
            injectWatchdog.restart();
        else
            injectWatchdog.stop();
    }

    Timer {
        id: raiseTimer
        interval: 80
        repeat: false
        onTriggered: {
            const pending = root._pendingCapture;
            root._pendingCapture = null;
            if (!pending)
                return;
            const live = pending.address ? (root.findWindow({ address: pending.address }) || pending.win) : pending.win;
            root._runCapture(pending.args, live, pending.cb);
        }
    }

    Timer {
        id: focusTimer
        interval: 50
        repeat: true
        onTriggered: {
            root._focusTries += 1;
            if (!focusVerifyProc.running)
                focusVerifyProc.running = true;
        }
    }

    Process {
        id: focusVerifyProc
        running: false
        command: ["sh", "-c", "hyprctl -j activewindow; printf '\
__AX_SPLIT__\
'; hyprctl -j monitors"]
        stdout: StdioCollector {}
        onExited: () => {
            Qt.callLater(() => {
                root.consumeFocusVerify((focusVerifyProc.stdout && focusVerifyProc.stdout.text) || "");
            });
        }
    }

    Connections {
        target: Screenshot
        function onSilentCaptureReady(result) {
            if (root.hudHiddenForCapture)
                root.hudHiddenForCapture = false;
            const cb = root._actionCb;
            root._actionCb = null;
            const extra = root._captureMeta;
            root._captureMeta = null;
            if (!cb)
                return;
            if (extra)
                cb(Object.assign({}, result || {}, extra));
            else
                cb(result);
        }
    }

    Connections {
        target: Visibilities
        function onCurrentActiveModuleChanged() {
            if (root.sessionActive && Visibilities.currentActiveModule !== "assistant")
                root.end({ restoreSpotlight: false });
        }
    }

    Connections {
        target: GlobalStates
        function onLockscreenVisibleChanged() {
            if (GlobalStates.lockscreenVisible && root.sessionActive)
                root.end({ restoreSpotlight: false });
        }
    }

    Connections {
        target: Config.ai.executionProfile
        function onComputerUseChanged() {
            if (String(Config.ai.executionProfile.computerUse) === "Never" && root.sessionActive)
                root.end({ restoreSpotlight: true });
        }
    }
}
