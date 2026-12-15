pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import qs.modules.services
import qs.modules.globals
import qs.config
import "MonitorGeometry.js" as MonitorGeometry

QtObject {
    id: root

    signal screenshotCaptured(string path) // Generic signal (maybe unused now for per-monitor)
    signal monitorScreenshotReady(string monitorName, string path) // NEW: Signal for per-monitor readiness
    signal errorOccurred(string message)
    signal windowListReady(var windows)
    signal monitorsListReady(var monitors)
    signal lensImageReady(string path)
    signal imageSaved(string path) // New signal for Overlay

    property string tempPathBase: "/tmp/ambxst+_freeze"
    property string cropPath: "/tmp/ambxst+_crop.png"
    property string lensPath: "/tmp/image.png"
    
    property string captureMode: "normal"
    
    property string screenshotsDir: ""
    property string finalPath: ""
    property string previewPath: ""
    
    property var _activeWorkspaceIds: []
    property var monitors: [] // List of monitor objects
    property var _pendingCrop: null
    
    // Selection state to synchronize UI across monitors
    property int selectionX: 0
    property int selectionY: 0
    property int selectionW: 0
    property int selectionH: 0
    
    // Store monitor scale factor for coordinate scaling
    property real monitorScale: 1.0

    property bool _initialized: false

    function initialize() {
        if (_initialized) return;
        _initialized = true;
        xdgProcess.running = true;
    }

    // Process to resolve XDG_PICTURES_DIR
    property Process xdgProcess: Process {
        id: xdgProcess
        command: ["bash", "-c", "xdg-user-dir PICTURES"]
        stdout: StdioCollector {
             onTextChanged: {
                // Not running immediately, handled in onExited
             }
        }
        running: false
        onExited: exitCode => {
            if (exitCode === 0) {
                var dir = xdgProcess.stdout.text.trim()
                if (dir === "") {
                    dir = Quickshell.env("HOME") + "/Pictures"
                }
                root.screenshotsDir = dir + "/Screenshots"
                ensureDirProcess.running = true
            }
        }
    }

    property Process ensureDirProcess: Process {
        id: ensureDirProcess
        command: ["mkdir", "-p", root.screenshotsDir]
    }

    // One grim process per monitor, all started in parallel; completion is
    // tracked via _pendingFreezes so we never string-build shell commands
    // with untrusted monitor names.
    property int _pendingFreezes: 0
    property bool _freezeFailed: false

    property Component grimProcComp: Component {
        Process {
            property string monitorName: ""
            property string outputPath: ""
            command: ["grim", "-s", "1", "-o", monitorName, outputPath]
            running: true
            onExited: (exitCode, exitStatus) => {
                if (exitCode !== 0) root._freezeFailed = true;
                root._pendingFreezes--;
                destroy();
                if (root._pendingFreezes === 0) {
                    root.freezeBatchFinished();
                }
            }
        }
    }

    function freezeBatchFinished() {
        root._freezing = false;
        if (root._freezeFailed) {
            root._freezeFailed = false;
            root.errorOccurred("Failed to capture screen (grim)");
            return;
        }
        // Notify all monitors that their screenshot is ready
        for (var i = 0; i < root.monitors.length; i++) {
            var m = root.monitors[i];
            var path = root.tempPathBase + "_" + m.name + ".png";
            root.monitorScreenshotReady(m.name, path);
        }
        // Also emit generic for compatibility?
        root.screenshotCaptured(root.tempPathBase + "_ALL.png") // Dummy path?
    }
    
    // Process for fetching monitors
    property Process monitorsProcess: Process {
        id: monitorsProcess
        command: ["axctl", "monitor", "list"]
        stdout: StdioCollector {}
        onExited: exitCode => {
            if (exitCode === 0) {
                try {
                    var rawMonitors = JSON.parse(monitorsProcess.stdout.text)
                    var normalized = rawMonitors.map(m => ({
                        ...MonitorGeometry.monitorDescriptor({
                            name: m.name,
                            width: m.width,
                            height: m.height,
                            scale: m.scale,
                            logical_width: m.logical_width,
                            logical_height: m.logical_height,
                            transform: m.metadata?.transform,
                            x: m.metadata?.x,
                            y: m.metadata?.y
                        }),
                        id: m.id,
                        width: m.width,
                        height: m.height,
                        refresh_rate: m.refresh_rate,
                        focused: m.is_focused,
                        x: m.metadata ? m.metadata.x : 0,
                        y: m.metadata ? m.metadata.y : 0,
                        transform: m.metadata ? m.metadata.transform : 0,
                        activeWorkspace: m.metadata ? { id: m.metadata.visible_workspace ?? m.metadata.active_workspace } : null
                    }))
                    // Freeze geometry belongs to the captured output snapshot.
                    var ids = []
                    for (var i = 0; i < normalized.length; i++) {
                        if (normalized[i].activeWorkspace) {
                            ids.push(normalized[i].activeWorkspace.id)
                        }
                    }
                    root._activeWorkspaceIds = ids
                    clientsProcess.running = true

                    root.monitorsListReady(normalized)
                } catch (e) {
                    console.warn("Screenshot: Failed to parse monitors: " + e.message)
                    root.errorOccurred("Failed to parse monitors")
                }
            } else {
                console.warn("Screenshot: Failed to fetch monitors")
                root.errorOccurred("Failed to fetch monitors")
            }
        }
    }

    // Process for fetching windows
    property Process clientsProcess: Process {
        id: clientsProcess
        command: ["axctl", "window", "list"]
        stdout: StdioCollector {}
        onExited: exitCode => {
            if (exitCode === 0) {
                try {
                    var allClients = JSON.parse(clientsProcess.stdout.text)
                    var activeIds = root._activeWorkspaceIds
                    var normalizedClients = allClients.map(c => ({
                        id: c.id,
                        app_id: c.app_id,
                        title: c.title,
                        is_floating: c.is_floating,
                        is_focused: c.is_focused,
                        is_fullscreen: c.is_fullscreen,
                        is_hidden: c.is_hidden,
                        workspace_id: c.workspace_id,
                        pinned: c.metadata ? c.metadata.pinned : false,
                        workspace: { id: c.workspace_id },
                        at: [c.metadata ? c.metadata.x : 0, c.metadata ? c.metadata.y : 0],
                        size: [c.metadata ? c.metadata.width : 0, c.metadata ? c.metadata.height : 0]
                    }))
                    
                    var filteredClients = normalizedClients.filter(c => {
                        return c.pinned || (activeIds.length > 0 && activeIds.includes(c.workspace.id))
                    })
                    root.windowListReady(filteredClients)
                } catch (e) {
                    console.warn("Screenshot: Error processing windows: " + e.message)
                }
            }
        }
    }

    // Process for cropping/saving
    property Process cropProcess: Process {
        id: cropProcess
        // command set dynamically
        onExited: exitCode => {
            if (exitCode === 0) {
                if (root.captureMode === "ocr" || root.captureMode === "qr") {
                    root._runRecognition(root.captureMode, root.finalPath);
                    root.captureMode = "normal";
                } else if (root.captureMode === "lens") {
                    root.runLensScript()
                    root.captureMode = "normal" 
                } else {
                    copyProcess.running = true
                    root.previewPath = root.finalPath
                    root.imageSaved(root.finalPath)
                }
            } else {
                root.errorOccurred("Failed to save image")
            }
        }
    }

    property Process verifyCaptureProcess: Process {
        command: ["identify", "-format", "%w %h", root._pendingCrop ? root._pendingCrop.source : ""]
        stdout: StdioCollector {}
        onExited: exitCode => {
            const pending = root._pendingCrop;
            root._pendingCrop = null;
            const dimensions = verifyCaptureProcess.stdout.text.trim().split(/\s+/).map(Number);
            if (exitCode !== 0 || !pending || !MonitorGeometry.captureDimensionsMatch(pending.monitor, dimensions[0], dimensions[1])) {
                root.errorOccurred("Captured output dimensions do not match monitor geometry");
                return;
            }
            cropProcess.command = ["convert", pending.source, "-crop", pending.geometry, pending.destination];
            cropProcess.running = true;
        }
    }

    property Process copyProcess: Process {
        id: copyProcess
        command: ["bash", "-c", `cat "${root.finalPath}" | wl-copy --type image/png`]
        stderr: StdioCollector {
            onStreamFinished: {
                if (text.length > 0) console.warn("Screenshot Copy Error: " + text)
            }
        }
        onExited: exitCode => {
            if (exitCode !== 0) {
                console.warn("Failed to copy to clipboard (Exit code: " + exitCode + ")")
            }
        }
    }

    property Process lensProcess: Process {
        id: lensProcess
        stdout: StdioCollector {}
        stderr: StdioCollector {}
        onExited: exitCode => {
            if (exitCode === 0) {
                console.log("Screenshot: Google Lens script executed successfully")
            } else {
                root.errorOccurred("Failed to open Google Lens: " + lensProcess.stderr.text)
            }
        }
    }

    // Prevent double execution
    property bool _freezing: false

    function freezeScreen() {
        if (_freezing) return;
        _freezing = true;

        // FAST PATH: Use Quickshell.screens to start freeze immediately
        // Map Quickshell screens to the format expected (physical dimensions)
        var qsScreens = Quickshell.screens;
        var mappedMonitors = [];
        for (var i = 0; i < qsScreens.length; i++) {
             var s = qsScreens[i];
             const monitor = AxctlService.monitorFor(s);
             mappedMonitors.push({
                 ...MonitorGeometry.monitorDescriptor(monitor, s),
                 id: i
             });
        }
        root.monitors = mappedMonitors;
        
        // Trigger freeze immediately
        root.executeFreezeBatch();

		root.fetchWindows();
    }
    
    function fetchWindows() {
        // Start fetching full metadata (workspaces) for Window Mode
        monitorsProcess.running = true
    }
    
    function executeFreezeBatch() {
        if (root.monitors.length === 0) {
            console.warn("Screenshot: No monitors found to freeze");
            _freezing = false;
            return;
        }
        
        // Run grim for all monitors in parallel, one array-arg Process each
        root._pendingFreezes = 0;
        root._freezeFailed = false;
        for (var i = 0; i < root.monitors.length; i++) {
            var m = root.monitors[i];
            var path = root.tempPathBase + "_" + m.name + ".png";
            root._pendingFreezes++;
            grimProcComp.createObject(root, {
                monitorName: m.name,

                outputPath: path
            });
        }
    }

    function getTimestamp() {
        var d = new Date()
        var pad = (n) => n < 10 ? '0' + n : n;
        return d.getFullYear() + '-' + 
               pad(d.getMonth() + 1) + '-' + 
               pad(d.getDate()) + '-' + 
               pad(d.getHours()) + '-' + 
               pad(d.getMinutes()) + '-' + 
               pad(d.getSeconds());
    }

    // Modified processRegion to handle per-monitor cropping
    // It finds the monitor for the given coords, loads THAT monitor's freeze file, and crops.
    function processRegion(x, y, w, h, outputName = "", originX = null, originY = null) {
        if (root.captureMode === "ocr" || root.captureMode === "qr") {
            root.finalPath = "/tmp/ambxst+_" + root.captureMode + ".png";
        } else if (root.captureMode === "lens") {
            root.finalPath = root.lensPath;
        } else {
            if (root.screenshotsDir === "") {
                root.screenshotsDir = Quickshell.env("HOME") + "/Pictures/Screenshots"
            }
            var filename = "Screenshot_" + getTimestamp() + ".png"
            root.finalPath = root.screenshotsDir + "/" + filename
        }
        
        // Find monitor for these global logical coordinates
        const m = MonitorGeometry.monitorForRegion(root.monitors, x, y, outputName);
        if (!m) {
            root.errorOccurred("Selected output is unavailable");
            return;
        }

        // Calculate coordinates relative to that monitor
        // The selector overlay and screenshot output are both monitor-local.
        // Use the selector's origin when provided, avoiding coordinate drift
        // from compositor metadata that differs by fractional scale/rotation.
        var crop = MonitorGeometry.cropRect(x, y, w, h, m, originX, originY);
        
        // Convert to physical coordinates for cropping the PHYSICAL grim output for THIS monitor
        // Grim output for a single monitor is just size WxH (physical).
        if (!crop) {
            root.errorOccurred("Selection is outside the captured output");
            return;
        }
        var physX = crop.x;
        var physY = crop.y;
        var physW = crop.width;
        var physH = crop.height;
        
        console.log(`Screenshot: Cropping on monitor ${m.name} (Scale ${m.scale})`);
        const captureScale = MonitorGeometry.scaleFactor(m.scale);
        console.log(`Screenshot: Logical Local: ${physX / captureScale},${physY / captureScale} ${w}x${h} -> Physical: ${physX},${physY} ${physW}x${physH}`);
        
        var srcPath = root.tempPathBase + "_" + m.name + ".png";
        
        // convert input.png -crop WxH+X+Y output.png
        var geom = `${physW}x${physH}+${physX}+${physY}`;
        root._pendingCrop = { monitor: m, source: srcPath, geometry: geom, destination: root.finalPath };
        verifyCaptureProcess.running = true;
    }

    function processFullscreen() {
        if (root.captureMode === "lens") {
            root.finalPath = root.lensPath;
        } else {
            if (root.screenshotsDir === "") {
                root.screenshotsDir = Quickshell.env("HOME") + "/Pictures/Screenshots"
            }
            var filename = "Screenshot_" + getTimestamp() + ".png"
            root.finalPath = root.screenshotsDir + "/" + filename
        }

        // Fullscreen capture usually means "All Screens" or "Current Screen"?
        // The previous implementation was "All Screens".
        // But users usually want "Current Screen" if they click on a screen.
        // However, if we want ALL screens stitched, we'd need to stitch them ourselves now.
        // Let's assume the user clicked on a specific screen, so we capture THAT screen.
        // We need to know WHICH screen was clicked. 
        // But processFullscreen() takes no arguments currently.
        // We should modify it to take a monitor name or coords.
        
        // For now, let's implement "Capture Monitor under Mouse" if possible?
        // Or if we can't easily, maybe we just stitch them all?
        // Stitching is complex. 
        
        // Let's try to infer from mouse position? We don't have it here.
        // Let's assume the focused monitor?
        // Let's default to primary or first monitor for safety if no context provided.
        // Ideally, we update ScreenshotTool to pass the screen name.
        
        // TEMPORARY: Just capture the first monitor to verify the pipeline works.
        // Or better: Re-run grim without -o to get the full stitched image again?
        // That duplicates work but is safest for "Full Screenshot".
        
        var cmd = ["grim", root.finalPath];
        cropProcess.command = cmd;
        cropProcess.running = true;
    }
    
    // Overloaded processFullscreen to take a screen name (for "Screen" mode on specific monitor)
    function processMonitorScreen(monitorName) {
         if (root.captureMode === "lens") {
            root.finalPath = root.lensPath;
        } else {
            if (root.screenshotsDir === "") {
                root.screenshotsDir = Quickshell.env("HOME") + "/Pictures/Screenshots"
            }
            var filename = "Screenshot_" + getTimestamp() + ".png"
            root.finalPath = root.screenshotsDir + "/" + filename
        }
        
        var srcPath = root.tempPathBase + "_" + monitorName + ".png";
        cropProcess.command = ["cp", srcPath, root.finalPath];
        cropProcess.running = true;
    }

    property Process openScreenshotsProcess: Process {
        id: openScreenshotsProcess
        command: ["xdg-open", root.screenshotsDir]
    }

    function openScreenshotsFolder() {
        if (root.screenshotsDir === "") {
             openScreenshotsProcess.command = ["xdg-open", Quickshell.env("HOME") + "/Pictures/Screenshots"];
        } else {
             openScreenshotsProcess.command = ["xdg-open", root.screenshotsDir];
        }
        openScreenshotsProcess.running = true;
    }

    function runLensScript() {
        var scriptPath = Qt.resolvedUrl("../../scripts/google_lens.sh").toString().replace("file://", "");
        verifyImageProcess.command = ["test", "-f", root.lensPath];
        verifyImageProcess.running = true;
    }
    
    property Process verifyImageProcess: Process {
        id: verifyImageProcess
        onExited: exitCode => {
            if (exitCode === 0) {
                var scriptPath = Qt.resolvedUrl("../../scripts/google_lens.sh").toString().replace("file://", "");
                lensProcess.command = ["bash", scriptPath];
                lensProcess.running = true;
            } else {
                root.errorOccurred("Image file not ready for Google Lens")
            }
        }
    }

    function ocrLangs() {
        var cfg = Config.system.ocr;
        var langs = [];
        if (cfg) {
            if (cfg.eng !== false) langs.push("eng");
            if (cfg.spa !== false) langs.push("spa");
            if (cfg.lat === true) langs.push("lat");
            if (cfg.jpn === true) langs.push("jpn");
            if (cfg.chi_sim === true) langs.push("chi_sim");
            if (cfg.chi_tra === true) langs.push("chi_tra");
            if (cfg.kor === true) langs.push("kor");
        } else {
            langs = ["eng", "spa"];
        }
        if (langs.length === 0) langs.push("eng");
        return langs.join("+");
    }

    function _runRecognition(kind, imagePath) {
        if (kind === "ocr") {
            ocrProcess.command = ["tesseract", imagePath, "-", "-l", ocrLangs()];
            ocrProcess.running = true;
        } else {
            qrProcess.command = ["zbarimg", "-q", "--raw", imagePath];
            qrProcess.running = true;
        }
    }

    property Process ocrProcess: Process {
        stdout: StdioCollector {}
        stderr: StdioCollector {}
        onExited: (exitCode) => {
            const text = (ocrProcess.stdout.text || "").replace(/^\s+|\s+$/g, "");
            if (text.length > 0) {
                Quickshell.execDetached(["bash", "-c", "printf '%s' " + JSON.stringify(text) + " | wl-copy --type text/plain"]);
                Notifications.notifyInternal({
                    summary: "OCR Result",
                    body: "Text copied to clipboard",
                    appName: "OCR"
                });
            } else {
                Notifications.notifyInternal({
                    summary: "OCR Result",
                    body: "No text detected",
                    appName: "OCR"
                });
            }
        }
    }

    property Process qrProcess: Process {
        stdout: StdioCollector {}
        stderr: StdioCollector {}
        onExited: (exitCode) => {
            const text = (qrProcess.stdout.text || "").replace(/^\s+|\s+$/g, "");
            if (text.length > 0) {
                Quickshell.execDetached(["bash", "-c", "printf '%s' " + JSON.stringify(text) + " | wl-copy --type text/plain"]);
                Notifications.notifyInternal({
                    summary: "QR/Barcode Result",
                    body: "Content copied to clipboard",
                    appName: "QR"
                });
            } else {
                Notifications.notifyInternal({
                    summary: "QR/Barcode Result",
                    body: "No code detected",
                    appName: "QR"
                });
            }
        }
    }

    // Silent computer-use capture. Never opens the human overlay.
    signal silentCaptureReady(var result)

    property bool _silentBusy: false
    property var _silentQueue: []
    property var _silentMeta: ({})
    property string _silentRaw: ""
    property string _silentOut: ""
    property Process silentIdentify: Process {
        command: ["identify", "-format", "%w %h", root._silentRaw]
        stdout: StdioCollector {}
        onExited: exitCode => {
            const opts = root._silentMeta || {};
            const dimensions = silentIdentify.stdout.text.trim().split(/\s+/).map(Number);
            if (exitCode !== 0 || !MonitorGeometry.captureDimensionsMatch(
                    { captureWidth: opts.capture_width, captureHeight: opts.capture_height },
                    dimensions[0], dimensions[1])) {
                root._silentDone({ error: "Captured output dimensions do not match monitor geometry" });
                return;
            }
            const cropW = Number(opts.cropW || 0);
            const cropH = Number(opts.cropH || 0);
            if (cropW > 0 && cropH > 0) {
                const geom = Math.round(cropW) + "x" + Math.round(cropH)
                    + "+" + Math.round(opts.cropX || 0) + "+" + Math.round(opts.cropY || 0);
                silentCrop.command = ["convert", root._silentRaw, "-crop", geom, "+repage", root._silentOut];
            } else {
                silentCrop.command = ["cp", root._silentRaw, root._silentOut];
            }
            silentCrop.running = true;
        }
    }

    function captureSilent(opts) {
        opts = opts || {};
        if (root._silentBusy) {
            root._silentQueue = root._silentQueue.concat([opts]);
            return;
        }
        root._silentBusy = true;
        root._silentMeta = opts;
        const stamp = Date.now();
        root._silentRaw = "/tmp/ambxst+_cu_" + stamp + "_raw.png";
        root._silentOut = "/tmp/ambxst+_cu_" + stamp + ".png";
        const cmd = ["grim"];
        if (opts.includeCursor !== false)
            cmd.push("-c");
        if (opts.fullScreen) {
            cmd.push("-s", "1", root._silentRaw);
        } else if (opts.monitor) {
            cmd.push("-s", "1", "-o", String(opts.monitor), root._silentRaw);
        } else {
            cmd.push(root._silentRaw);
        }
        silentGrim.command = cmd;
        silentGrim.running = true;
    }

    function _silentDone(result) {
        root._silentBusy = false;
        root.silentCaptureReady(result);
        if (root._silentQueue.length > 0) {
            const next = root._silentQueue[0];
            root._silentQueue = root._silentQueue.slice(1);
            Qt.callLater(() => root.captureSilent(next));
        }
    }

    property Process silentGrim: Process {
        id: silentGrim
        onExited: exitCode => {
            if (exitCode !== 0) {
                root._silentDone({ error: "Failed to capture screen (grim)" });
                return;
            }
            const opts = root._silentMeta || {};
            const cropW = Number(opts.cropW || 0);
            const cropH = Number(opts.cropH || 0);
            if ((cropW > 0 && cropH > 0) || (opts.monitor && opts.capture_width && opts.capture_height)) {
                silentIdentify.running = true;
                return;
            }
            silentCrop.command = ["cp", root._silentRaw, root._silentOut];
            silentCrop.running = true;
        }
    }

    property Process silentCrop: Process {
        id: silentCrop
        onExited: exitCode => {
            if (exitCode !== 0) {
                root._silentDone({
                    path: root._silentRaw,
                    origin_x: root._silentMeta.origin_x || 0,
                    origin_y: root._silentMeta.origin_y || 0,
                    monitor_scale: root._silentMeta.monitor_scale || 1,
                    monitor: root._silentMeta.monitor || "",
                    crop_x: 0,
                    crop_y: 0,
                    cropped_to_window: false,
                    window_title: root._silentMeta.window_title || "",
                    window_off_screen: !!root._silentMeta.window_off_screen,
                    include_cursor: root._silentMeta.includeCursor !== false
                });
                return;
            }
            const opts = root._silentMeta || {};
            root._silentDone({
                path: root._silentOut,
                origin_x: opts.origin_x || 0,
                origin_y: opts.origin_y || 0,
                monitor_scale: opts.monitor_scale || 1,
                monitor: opts.monitor || "",
                crop_x: opts.cropX || 0,
                crop_y: opts.cropY || 0,
                cropped_to_window: !!opts.cropped_to_window,
                window_title: opts.window_title || "",
                window_off_screen: !!opts.window_off_screen,
                include_cursor: opts.includeCursor !== false
            });
        }
    }
}
