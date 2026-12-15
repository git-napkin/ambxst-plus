pragma Singleton
import QtQuick
import Quickshell
import Quickshell.Io
import qs.modules.globals
import qs.modules.services
import "MonitorGeometry.js" as MonitorGeometry
import "LocalMcpCaptureReference.js" as CaptureReference

Singleton {
    id: root

    property alias enabled: controller.enabled
    property alias contextProvider: controller.contextProvider
    property alias pendingRequest: controller.pendingRequest
    property bool sessionActive: false
    property bool brokerReady: false
    property string sessionId: ""
    property int generation: 0
    property int nextTargetRevision: 1
    property var outputRevisionEntries: []
    property string brokerScript: Qt.resolvedUrl("../../integrations/local-mcp/app_broker.py").toString().replace("file://", "")
    property var brokerBindings: ({})
    property int captureAttemptGeneration: 0
    property var _completedCaptureReference: null
    readonly property int completedCaptureReferenceTtlMs: 15000

    signal brokerDecision(var handle, bool approved)
    signal fakeActionApproved(var request)

    LocalMcpConsentController {
        id: controller
        enabled: false
        contextProvider: (target, action) => root.currentContext(target, action)
    }

    Connections {
        target: controller
        function onBrokerDecision(handle, approved) {
            root.brokerDecision(handle, approved);
        }
        function onFakeActionApproved(request) {
            root.fakeActionApproved(request);
        }
        function onSessionStopRequested() {
            root.stopSession();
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
            "XDG_RUNTIME_DIR": Quickshell.env("XDG_RUNTIME_DIR") || "",
            "WAYLAND_DISPLAY": Quickshell.env("WAYLAND_DISPLAY") || "",
            "HYPRLAND_INSTANCE_SIGNATURE": Quickshell.env("HYPRLAND_INSTANCE_SIGNATURE") || ""
        })
        onStarted: {
            broker.write(JSON.stringify({ type: "session", sessionId: root.sessionId,
                generation: root.generation }) + "\n");
        }
        stdout: SplitParser {
            onRead: line => root.handleBrokerLine(line)
        }
        onExited: exitCode => {
            root.shutdownTimer.stop();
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

    property Timer completedCaptureReferenceTimer: Timer {
        interval: 250
        repeat: true
        running: !!root._completedCaptureReference
        onTriggered: root.validateCompletedCaptureReference()
    }

    Connections {
        target: GlobalStates
        function onLockscreenVisibleChanged() {
            root.appLockChanged(GlobalStates.lockscreenVisible);
        }
    }

    function receiveBrokerRequest(payload) {
        const isCaptureRequest = !!payload && payload.type === "request"
            && payload.action === "capture_named_output";
        if (isCaptureRequest) {
            captureAttemptGeneration++;
            invalidateCompletedCaptureReference();
        }
        if (!sessionActive || !brokerReady || !payload || payload.type !== "request"
                || !["capture_named_output", "set_monitor_brightness"].includes(payload.action))
            return false;
        const isBrightness = payload.action === "set_monitor_brightness";
        if (isBrightness && Object.values(brokerBindings).some(binding =>
                binding.action === "brightness.set_named_monitor"
                    && ["approved", "dispatching"].includes(binding.phase)))
            return false;
        if (isBrightness && (!Number.isInteger(payload.value) || payload.value < 1 || payload.value > 100))
            return false;
        const context = currentContext(payload.target, isBrightness ? "brightness.set_named_monitor" : "capture.named_output");
        if (!context)
            return false;
        const accepted = controller.receiveBrokerRequest({
            handle: payload.handle,
            connectionId: payload.connectionId,
            peerUid: payload.peerUid,
            peerPid: payload.peerPid,
            action: isBrightness ? "brightness.set_named_monitor" : "capture.named_output",
            target: payload.target,
            targetRevision: context.targetRevision,
            expiresAt: payload.expiresAt,
            ...(isBrightness ? { value: payload.value, monitorIdentity: context.brightnessIdentity }
                : { geometry: { width: context.outputGeometry.captureWidth,
                    height: context.outputGeometry.captureHeight } })
        });
        if (!accepted)
            return false;
        if (isCaptureRequest)
            controller.pendingRequest.captureAttemptGeneration = captureAttemptGeneration;
        return rememberBrokerBinding(controller.pendingRequest);
    }

    function rememberBrokerBinding(request) {
        if (!request)
            return false;
        const current = currentContext(request.target, request.action);
        if (!current || current.sessionId !== request.appSessionId
                || current.generation !== request.generation
                || current.targetRevision !== request.targetRevision)
            return false;
        brokerBindings = Object.assign({}, brokerBindings, {
            [request.handle]: {
                handle: request.handle,
                sessionId: request.appSessionId,
                generation: request.generation,
                target: request.target,
                targetRevision: request.targetRevision,
                outputIdentity: current.outputIdentity,
                action: request.action,
                width: request.geometry ? request.geometry.width : 0,
                height: request.geometry ? request.geometry.height : 0,
                captureAttemptGeneration: request.captureAttemptGeneration || 0,
                monitorIdentity: request.monitorIdentity || "",
                value: request.value || 0,
                expiresAt: request.expiresAt,
                phase: "pending"
            }
        });
        return true;
    }

    function removeBrokerBinding(handle) {
        if (!brokerBindings[handle])
            return;
        const next = Object.assign({}, brokerBindings);
        delete next[handle];
        brokerBindings = next;
    }

    function bindingMatchesCurrent(binding) {
        if (!binding || !sessionActive || !brokerReady
                || GlobalStates.lockscreenVisible || Date.now() >= binding.expiresAt)
            return false;
        const current = currentContext(binding.target, binding.action);
        return !!current && current.locked === false
            && current.sessionId === binding.sessionId
            && current.generation === binding.generation
            && current.target === binding.target
            && current.targetRevision === binding.targetRevision
            && current.outputIdentity === binding.outputIdentity
            && (binding.action === "brightness.set_named_monitor"
                ? current.brightnessIdentity === binding.monitorIdentity
                : current.outputGeometry.captureWidth === binding.width
                    && current.outputGeometry.captureHeight === binding.height);
    }

    function invalidateCompletedCaptureReference() {
        _completedCaptureReference = null;
        completedCaptureReferenceTimer.stop();
    }

    function validateCompletedCaptureReference() {
        const reference = _completedCaptureReference;
        if (!reference)
            return false;
        const current = currentContext(reference.target, "capture.named_output");
        if (!CaptureReference.matches(reference, current, Date.now())) {
            invalidateCompletedCaptureReference();
            return false;
        }
        return true;
    }

    function recordCompletedCapture(binding, success) {
        if (!binding || binding.action !== "capture.named_output"
                || binding.captureAttemptGeneration !== captureAttemptGeneration
                || !sessionActive || !brokerReady || GlobalStates.lockscreenVisible)
            return false;
        const current = currentContext(binding.target, binding.action);
        const reference = CaptureReference.commit(binding, success, captureAttemptGeneration,
            current, Date.now(), completedCaptureReferenceTtlMs,
            Qt.createUuid().replace(/[{}-]/g, "").toLowerCase());
        if (!reference) {
            invalidateCompletedCaptureReference();
            return false;
        }
        _completedCaptureReference = reference;
        completedCaptureReferenceTimer.restart();
        return true;
    }

    function bindingMessage(type, binding, approved) {
        if (!approved)
            return { type: type, handle: binding.handle, approved: false };
        const result = { type: type, handle: binding.handle, approved: true,
            sessionId: binding.sessionId, generation: binding.generation,
            target: binding.target, targetRevision: binding.targetRevision };
        if (binding.action === "brightness.set_named_monitor") {
            result.monitorIdentity = binding.monitorIdentity;
            result.value = binding.value;
        } else {
            result.width = binding.width;
            result.height = binding.height;
        }
        return result;
    }

    function currentContext(target, action) {
        if (!sessionActive || GlobalStates.lockscreenVisible)
            return null;
        const appSessionId = sessionId;
        const generationSnapshot = generation;
        const screens = Quickshell.screens;
        if (screens.filter(screen => screen && screen.name === target).length !== 1)
            return null;
        for (let i = 0; i < screens.length; i++) {
            const screen = screens[i];
            if (!screen || screen.name !== target)
                continue;
            const monitor = AxctlService.monitorFor(screen);
            const descriptor = MonitorGeometry.monitorDescriptor(monitor, screen);
            const outputIdentity = JSON.stringify([
                screen.name,
                String(monitor?.id ?? ""),
                String(monitor?.serial ?? ""),
                String(monitor?.make ?? ""),
                String(monitor?.model ?? screen.model ?? ""),
                String(monitor?.description ?? "")
            ]);
            const width = Number(descriptor.captureWidth || descriptor.width || screen.width);
            const height = Number(descriptor.captureHeight || descriptor.height || screen.height);
            if (!Number.isInteger(width) || !Number.isInteger(height) || width <= 0 || height <= 0)
                return null;
            const brightness = action === "brightness.set_named_monitor"
                ? Brightness.consentMonitorForScreen(screen.name) : null;
            if (action === "brightness.set_named_monitor" && !brightness)
                return null;
            const brightnessIdentity = brightness ? brightness.identity : "";
            const geometryKey = JSON.stringify([screen.name, width, height, descriptor.x,
                descriptor.y, descriptor.scale, descriptor.transform, descriptor.logicalWidth,
                descriptor.logicalHeight, outputIdentity, brightnessIdentity]);
            let revision = 0;
            for (let j = 0; j < outputRevisionEntries.length; j++) {
                if (outputRevisionEntries[j].target === screen.name) {
                    if (outputRevisionEntries[j].key === geometryKey)
                        revision = outputRevisionEntries[j].revision;
                    break;
                }
            }
            if (!revision) {
                revision = nextTargetRevision++;
                outputRevisionEntries = outputRevisionEntries.filter(entry => entry.target !== screen.name)
                    .concat([{ target: screen.name, key: geometryKey, revision: revision }]);
            }
            return { locked: false, sessionId: appSessionId, generation: generationSnapshot,
                target: screen.name, targetRevision: revision,
                outputIdentity: outputIdentity,
                brightnessIdentity: brightnessIdentity,
                outputGeometry: { captureWidth: width, captureHeight: height } };
        }
        return null;
    }

    function startSession() {
        if (sessionActive || broker.running || shutdownTimer.running || GlobalStates.lockscreenVisible)
            return false;
        generation++;
        captureAttemptGeneration++;
        sessionId = Qt.createUuid().replace(/[{}-]/g, "");
        nextTargetRevision = 1;
        outputRevisionEntries = [];
        controller.enabled = true;
        sessionActive = true;
        brokerReady = false;
        broker.running = true;
        return true;
    }

    function stopSession() {
        invalidateCompletedCaptureReference();
        captureAttemptGeneration++;
        if (!sessionActive && !broker.running)
            return false;
        cancelActiveRequests();
        controller.invalidate();
        controller.enabled = false;
        sessionActive = false;
        brokerReady = false;
        generation++;
        sessionId = "";
        outputRevisionEntries = [];
        brokerBindings = ({});
        if (broker.running) {
            broker.write('{"type":"shutdown"}\n');
            shutdownTimer.restart();
        }
        return true;
    }

    function cancelActiveRequests() {
        if (!broker.running)
            return;
        const handles = Object.keys(brokerBindings);
        for (let i = 0; i < handles.length; i++)
            broker.write(JSON.stringify({ type: "cancel", handle: handles[i] }) + "\n");
    }

    function handleBrokerLine(line) {
        let message;
        try { message = JSON.parse(line); } catch (_error) { return; }
        if (message.type === "ready") {
            brokerReady = true;
        } else if (message.type === "request") {
            if (!receiveBrokerRequest(message))
                broker.write(JSON.stringify({ type: "decision", handle: message.handle, approved: false }) + "\n");
        } else if (message.type === "before_capture" || message.type === "after_capture") {
            const binding = brokerBindings[message.handle];
            const expectedPhase = message.type === "before_capture" ? "approved" : "capturing";
            const approved = !!binding && binding.phase === expectedPhase
                && bindingMatchesCurrent(binding);
            if (approved)
                binding.phase = message.type === "before_capture" ? "capturing" : "complete";
            broker.write(JSON.stringify(bindingMessage(message.type + "_result",
                binding || { handle: message.handle }, approved)) + "\n");
            if (!approved)
                removeBrokerBinding(message.handle);
        } else if (message.type === "before_brightness") {
            const binding = brokerBindings[message.handle];
            const approved = !!binding && binding.action === "brightness.set_named_monitor"
                && binding.phase === "approved" && bindingMatchesCurrent(binding);
            if (approved)
                binding.phase = "dispatching";
            broker.write(JSON.stringify(bindingMessage("before_brightness_result",
                binding || { handle: message.handle }, approved)) + "\n");
            if (!approved)
                removeBrokerBinding(message.handle);
        } else if (message.type === "dispatch_brightness") {
            const binding = brokerBindings[message.handle];
            const selected = binding && binding.phase === "dispatching" && bindingMatchesCurrent(binding)
                ? Brightness.consentMonitorForScreen(binding.target) : null;
            if (!selected || selected.identity !== binding.monitorIdentity || message.target !== binding.target
                    || message.value !== binding.value
                    || !selected.monitor.setBrightnessWithConsent(binding.value / 100,
                        () => root.bindingMatchesCurrent(binding) && binding.phase === "dispatching",
                        success => {
                            const valid = success === true && root.bindingMatchesCurrent(binding);
                            broker.write(JSON.stringify(bindingMessage("brightness_dispatched", binding, valid)) + "\n");
                            if (!valid)
                                root.removeBrokerBinding(binding.handle);
                        })) {
                broker.write(JSON.stringify(bindingMessage("brightness_dispatched",
                    binding || { handle: message.handle }, false)) + "\n");
                removeBrokerBinding(message.handle);
            }
        } else if (message.type === "disconnected") {
            controller.connectionClosed(message.handle);
            removeBrokerBinding(message.handle);
        } else if (message.type === "complete") {
            const binding = brokerBindings[message.handle];
            if (binding && binding.action === "capture.named_output") {
                // The broker sends success only after every image chunk was acknowledged.
                if (message.success === true && binding.phase === "complete")
                    recordCompletedCapture(binding, true);
                else if (binding.captureAttemptGeneration === captureAttemptGeneration)
                    invalidateCompletedCaptureReference();
            }
            removeBrokerBinding(message.handle);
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
        invalidateCompletedCaptureReference();
        captureAttemptGeneration++;
        cancelActiveRequests();
        return controller.invalidate();
    }

    function appLockChanged(locked) {
        if (locked) {
            invalidateCompletedCaptureReference();
            cancelActiveRequests();
        }
        return controller.appLockChanged(locked);
    }

    Connections {
        target: root
        function onBrokerDecision(handle, approved) {
            if (!broker.running)
                return;
            const binding = brokerBindings[handle];
            if (!binding) {
                broker.write(JSON.stringify({ type: "decision", handle: handle, approved: false }) + "\n");
                return;
            }
            const currentApproval = approved === true && bindingMatchesCurrent(binding);
            if (currentApproval)
                binding.phase = "approved";
            broker.write(JSON.stringify(bindingMessage("decision", binding, currentApproval)) + "\n");
            if (!currentApproval)
                removeBrokerBinding(handle);
        }
    }
}
