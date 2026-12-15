pragma Singleton
import QtQuick
import Quickshell
import Quickshell.Io
import qs.modules.globals
import qs.modules.services
import "MonitorGeometry.js" as MonitorGeometry

Singleton {
    id: root

    property alias enabled: controller.enabled
    property alias contextProvider: controller.contextProvider
    property alias pendingRequest: controller.pendingRequest
    property bool sessionActive: false
    property bool brokerReady: false
    property string sessionId: ""
    property int generation: 0
    property string brokerScript: Qt.resolvedUrl("../../integrations/local-mcp/app_broker.py").toString().replace("file://", "")

    signal brokerDecision(var handle, bool approved)
    signal fakeActionApproved(var request)

    LocalMcpConsentController {
        id: controller
        enabled: false
        contextProvider: target => root.currentContext(target)
    }

    Connections {
        target: controller
        function onBrokerDecision(handle, approved) {
            root.brokerDecision(handle, approved);
        }
        function onFakeActionApproved(request) {
            root.fakeActionApproved(request);
        }
    }

    Process {
        id: broker
        command: ["python3", "-I", "-u", root.brokerScript]
        running: false
        stdinEnabled: true
        clearEnvironment: true
        environment: ({
            "PATH": Quickshell.env("PATH") || "/usr/bin:/bin",
            "XDG_RUNTIME_DIR": Quickshell.env("XDG_RUNTIME_DIR") || ""
        })
        stdout: SplitParser {
            onRead: line => root.handleBrokerLine(line)
        }
        onExited: exitCode => {
            root.brokerReady = false;
            if (root.sessionActive) {
                root.stopSession();
                console.warn("Local MCP consent broker exited with code " + exitCode);
            }
        }
    }

    property Timer shutdownTimer: Timer {
        interval: 500
        repeat: false
        onTriggered: {
            if (broker.running)
                broker.running = false;
        }
    }

    Connections {
        target: GlobalStates
        function onLockscreenVisibleChanged() {
            controller.appLockChanged(GlobalStates.lockscreenVisible);
        }
    }

    function receiveBrokerRequest(payload) {
        if (!sessionActive || !brokerReady || !payload || payload.type !== "request")
            return false;
        const context = currentContext(payload.target);
        if (!context)
            return false;
        return controller.receiveBrokerRequest({
            handle: payload.handle,
            connectionId: payload.connectionId,
            peerUid: payload.peerUid,
            peerPid: payload.peerPid,
            action: "fake.capture_named_output",
            target: payload.target,
            targetRevision: context.targetRevision,
            expiresAt: payload.expiresAt,
            geometry: { width: context.outputGeometry.captureWidth,
                height: context.outputGeometry.captureHeight }
        });
    }

    function currentContext(target) {
        if (!sessionActive || GlobalStates.lockscreenVisible)
            return null;
        const appSessionId = sessionId;
        const generationSnapshot = generation;
        const screens = Quickshell.screens;
        for (let i = 0; i < screens.length; i++) {
            const screen = screens[i];
            if (!screen || screen.name !== target)
                continue;
            const monitor = AxctlService.monitorFor(screen);
            const descriptor = MonitorGeometry.monitorDescriptor(monitor, screen);
            const width = Number(descriptor.captureWidth || descriptor.width || screen.width);
            const height = Number(descriptor.captureHeight || descriptor.height || screen.height);
            if (!Number.isInteger(width) || !Number.isInteger(height) || width <= 0 || height <= 0)
                return null;
            const revisionText = [screen.name, width, height, screen.devicePixelRatio || 1].join(":");
            let revision = 0;
            for (let j = 0; j < revisionText.length; j++)
                revision = ((revision * 31) + revisionText.charCodeAt(j)) >>> 0;
            return { locked: false, sessionId: appSessionId, generation: generationSnapshot,
                target: screen.name, targetRevision: revision,
                outputGeometry: { captureWidth: width, captureHeight: height } };
        }
        return null;
    }

    function startSession() {
        if (sessionActive || GlobalStates.lockscreenVisible)
            return false;
        generation++;
        sessionId = Qt.createUuid().replace(/[{}-]/g, "");
        controller.enabled = true;
        sessionActive = true;
        brokerReady = false;
        broker.running = true;
        return true;
    }

    function stopSession() {
        if (!sessionActive && !broker.running)
            return false;
        controller.invalidate();
        controller.enabled = false;
        sessionActive = false;
        brokerReady = false;
        generation++;
        sessionId = "";
        if (broker.running) {
            broker.write('{"type":"shutdown"}\n');
            shutdownTimer.restart();
        }
        return true;
    }

    function handleBrokerLine(line) {
        let message;
        try { message = JSON.parse(line); } catch (_error) { return; }
        if (message.type === "ready") {
            brokerReady = true;
        } else if (message.type === "request") {
            if (!receiveBrokerRequest(message))
                broker.write(JSON.stringify({ type: "decision", handle: message.handle, approved: false }) + "\n");
        } else if (message.type === "disconnected") {
            controller.connectionClosed(message.handle);
        }
    }

    function approve(handle) {
        return controller.approve(handle);
    }

    function reject(handle) {
        return controller.reject(handle);
    }

    function dismiss(handle) {
        return controller.dismiss(handle);
    }

    function connectionClosed(handle) {
        return controller.connectionClosed(handle);
    }

    function invalidate() {
        return controller.invalidate();
    }

    function appLockChanged(locked) {
        const invalidated = controller.appLockChanged(locked);
        if (locked)
            stopSession();
        return invalidated;
    }

    Connections {
        target: root
        function onBrokerDecision(handle, approved) {
            if (broker.running)
                broker.write(JSON.stringify({ type: "decision", handle: handle, approved: approved }) + "\n");
        }
    }
}
