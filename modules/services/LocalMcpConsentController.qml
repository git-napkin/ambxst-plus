import QtQml
import QtQuick
import "MonitorGeometry.js" as MonitorGeometry

// QML state boundary for a broker request. The broker handle must be minted
// by the app-owned broker and delivered over its private stdio channel.
// This controller never executes a desktop operation itself.
QtObject {
    id: root

    property bool enabled: false
    property var contextProvider: null
    property var clock: function() { return Date.now(); }
    property int expiryTimerIntervalOverride: -1
    property var pendingRequest: null
    property var usedHandles: ({})
    property var usedConnections: ({})
    property var enrolledAdapter: null
    onEnabledChanged: {
        if (!enabled)
            invalidate();
    }
    property Timer expiryTimer: Timer {
        interval: root.expiryTimerIntervalOverride >= 0
            ? root.expiryTimerIntervalOverride
            : (root.pendingRequest
                ? Math.max(1, root.pendingRequest.expiresAt - root.clock()) : 1)
        repeat: false
        onTriggered: root.invalidate()
    }

    signal brokerDecision(var handle, bool approved)
    signal fakeActionApproved(var request)
    signal fakeCaptureApproved(var request)
    signal captureApproved(var request)
    signal brightnessApproved(var request)
    signal sessionStopRequested()

    function _captureAction(action) {
        return action === "fake.capture_named_output" || action === "capture.named_output";
    }

    function _monitorBrightnessAction(action) {
        return action === "brightness.set_named_monitor";
    }

    function _clickAction(action) {
        return action === "click.named_output";
    }

    function _opaqueHandle(value) {
        return typeof value === "string" && /^[A-Za-z0-9_-]{43}$/.test(value);
    }

    function _contextMatches(request) {
        if (typeof contextProvider !== "function")
            return false;
        const current = contextProvider(request.target, request.action);
        return !!current
            && current.locked === false
            && current.sessionId === request.appSessionId
            && current.target === request.target
            && Number.isInteger(current.targetRevision)
            && current.targetRevision === request.targetRevision
            && current.generation === request.generation
            && (!_captureAction(request.action)
                || (_validOutputGeometry(current.outputGeometry)
                    && MonitorGeometry.captureDimensionsMatch(current.outputGeometry,
                        request.geometry.width, request.geometry.height)))
            && (!_monitorBrightnessAction(request.action)
                || (current.brightnessIdentity === request.monitorIdentity
                    && Number.isInteger(request.value) && request.value >= 1
                    && request.value <= 100))
            && (!_clickAction(request.action)
                || (current.captureReferenceId === request.captureId
                    && Number.isInteger(request.x) && request.x >= 0
                    && request.x < current.outputGeometry.captureWidth
                    && Number.isInteger(request.y) && request.y >= 0
                    && request.y < current.outputGeometry.captureHeight
                    && (!enrolledAdapter || (request.peerUid === enrolledAdapter.uid
                        && request.peerPid === enrolledAdapter.pid
                        && request.peerStart === enrolledAdapter.start))));
    }

    function _validGeometry(value) {
        return !!value && typeof value === "object" && Object.keys(value).length === 2
            && Object.prototype.hasOwnProperty.call(value, "width")
            && Object.prototype.hasOwnProperty.call(value, "height")
            && Number.isInteger(value.width) && value.width > 0 && value.width <= 8192
            && Number.isInteger(value.height) && value.height > 0 && value.height <= 8192
            && value.width * value.height <= 16777216;
    }

    function _validOutputGeometry(value) {
        return !!value && typeof value === "object"
            && Number.isInteger(value.captureWidth) && value.captureWidth > 0 && value.captureWidth <= 8192
            && Number.isInteger(value.captureHeight) && value.captureHeight > 0 && value.captureHeight <= 8192
            && value.captureWidth * value.captureHeight <= 16777216;
    }

    function receiveBrokerRequest(payload) {
        if (!enabled || pendingRequest || !payload || typeof payload !== "object")
            return false;
        const expectedKeys = ["handle", "connectionId", "peerUid", "peerPid", "peerStart",
            "action", "target", "targetRevision", "expiresAt"];
        if (_captureAction(payload.action))
            expectedKeys.push("geometry", "captureId");
        else if (payload.action === "brightness.set_named_monitor")
            expectedKeys.push("monitorIdentity", "value");
        else if (_clickAction(payload.action))
            expectedKeys.push("captureId", "x", "y", "width", "height", "previewData");
        else
            expectedKeys.push("value");
        if (Object.keys(payload).length !== expectedKeys.length
                || expectedKeys.some(key => !Object.prototype.hasOwnProperty.call(payload, key)))
            return false;
        if (!_opaqueHandle(payload.handle) || !_opaqueHandle(payload.connectionId)
                || payload.handle === payload.connectionId
                || usedHandles[payload.handle] || usedConnections[payload.connectionId]
                || !Number.isInteger(payload.peerUid) || payload.peerUid < 0
                || !Number.isInteger(payload.peerPid) || payload.peerPid <= 0
                || !Number.isInteger(payload.peerStart) || payload.peerStart <= 0
                || !["fake.set_brightness", "fake.capture_named_output", "capture.named_output",
                    "brightness.set_named_monitor", "click.named_output"].includes(payload.action)
                || (payload.action === "fake.set_brightness"
                    && (!Number.isInteger(payload.value) || payload.value < 10 || payload.value > 100))
                || (_captureAction(payload.action)
                    && (!_validGeometry(payload.geometry)
                        || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(payload.target)))
                || (_monitorBrightnessAction(payload.action)
                    && (!Number.isInteger(payload.value) || payload.value < 1 || payload.value > 100
                        || typeof payload.monitorIdentity !== "string"
                        || payload.monitorIdentity.length < 1 || payload.monitorIdentity.length > 256
                        || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(payload.target)))
                || (_clickAction(payload.action)
                    && (!/^[0-9a-f]{32}$/.test(payload.captureId)
                        || typeof payload.previewData !== "string" || payload.previewData.length < 16
                        || payload.previewData.length > 5592408
                        || !/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(payload.previewData)
                        || !Number.isInteger(payload.x) || payload.x < 0 || payload.x >= 8192
                        || !Number.isInteger(payload.y) || payload.y < 0 || payload.y >= 8192
                        || !Number.isInteger(payload.width) || payload.width <= 0 || payload.width > 8192
                        || !Number.isInteger(payload.height) || payload.height <= 0 || payload.height > 8192
                        || payload.width * payload.height > 16777216
                        || payload.x >= payload.width || payload.y >= payload.height
                        || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(payload.target)))
                || typeof payload.target !== "string" || !payload.target
                || payload.target.length > 128
                || !Number.isInteger(payload.targetRevision) || payload.targetRevision < 0
                || !Number.isFinite(payload.expiresAt))
            return false;

        const now = clock();
        if (payload.expiresAt <= now || payload.expiresAt > now + 60000)
            return false;
        if (typeof contextProvider !== "function")
            return false;
        const current = contextProvider(payload.target, payload.action);
        if (!current || current.locked !== false || current.target !== payload.target
                || current.targetRevision !== payload.targetRevision
                || !Number.isInteger(current.targetRevision)
                || typeof current.sessionId !== "string" || !current.sessionId
                || !Number.isInteger(current.generation))
            return false;
        if (_captureAction(payload.action)
                && (!_validOutputGeometry(current.outputGeometry)
                    || !MonitorGeometry.captureDimensionsMatch(current.outputGeometry,
                        payload.geometry.width, payload.geometry.height)))
            return false;
        if (_monitorBrightnessAction(payload.action)
                && current.brightnessIdentity !== payload.monitorIdentity)
            return false;
        if (_clickAction(payload.action)) {
            if (!/^[0-9a-f]{32}$/.test(current.captureReferenceId || "")
                    || current.captureReferenceId !== payload.captureId
                    || !_validOutputGeometry(current.outputGeometry)
                    || current.outputGeometry.captureWidth !== payload.width
                    || current.outputGeometry.captureHeight !== payload.height
                    || payload.x >= current.outputGeometry.captureWidth
                    || payload.y >= current.outputGeometry.captureHeight
                    || (enrolledAdapter && (enrolledAdapter.uid !== payload.peerUid
                        || enrolledAdapter.pid !== payload.peerPid
                        || enrolledAdapter.start !== payload.peerStart)))
                return false;
        }

        pendingRequest = {
            handle: payload.handle,
            connectionId: payload.connectionId,
            peerUid: payload.peerUid,
            peerPid: payload.peerPid,
            peerStart: payload.peerStart,
            peerLabel: "Local process session (UID " + payload.peerUid
                + ", PID " + payload.peerPid + ", start " + payload.peerStart + ")",
            adapterEnrolled: _clickAction(payload.action) && !!enrolledAdapter,
            action: payload.action,
            value: payload.value,
            monitorIdentity: payload.monitorIdentity,
            geometry: _captureAction(payload.action)
                ? { width: payload.geometry.width, height: payload.geometry.height } : null,
            captureId: payload.captureId || "",
            x: _clickAction(payload.action) ? payload.x : -1,
            y: _clickAction(payload.action) ? payload.y : -1,
            width: _clickAction(payload.action) ? payload.width : 0,
            height: _clickAction(payload.action) ? payload.height : 0,
            previewData: _clickAction(payload.action) ? payload.previewData : "",
            target: current.target,
            targetRevision: current.targetRevision,
            appSessionId: current.sessionId,
            generation: current.generation,
            expiresAt: payload.expiresAt,
            connectionOpen: true
        };
        expiryTimer.restart();
        return true;
    }

    function approve(handle) {
        const request = pendingRequest;
        if (!request || typeof handle !== "string" || handle !== request.handle)
            return false;
        if (clock() >= request.expiresAt || !request.connectionOpen
                || !_contextMatches(request)) {
            _resolve(request, false);
            return false;
        }
        _resolve(request, true);
        return true;
    }

    function approveEnrollment(handle) {
        const request = pendingRequest;
        if (!request || !_clickAction(request.action) || enrolledAdapter
                || typeof handle !== "string" || handle !== request.handle)
            return false;
        if (clock() >= request.expiresAt || !request.connectionOpen
                || !_contextMatches(request)) {
            _resolve(request, false);
            return false;
        }
        enrolledAdapter = { uid: request.peerUid, pid: request.peerPid,
            start: request.peerStart };
        // Enrollment is its own visible decision. Deny this click request so
        // it can never double as permission to dispatch input.
        _resolve(request, false);
        return true;
    }

    function reject(handle) {
        const request = pendingRequest;
        if (!request || typeof handle !== "string" || handle !== request.handle)
            return false;
        _resolve(request, false);
        return true;
    }

    function dismiss(handle) {
        return reject(handle);
    }

    function popupDismissed() {
        return pendingRequest ? dismiss(pendingRequest.handle) : false;
    }

    function appLockChanged(locked) {
        if (locked === true) {
            const invalidated = invalidate();
            sessionStopRequested();
            return invalidated;
        }
        return false;
    }

    function connectionClosed(handle) {
        const request = pendingRequest;
        if (!request || typeof handle !== "string" || handle !== request.handle)
            return false;
        request.connectionOpen = false;
        _resolve(request, false);
        return true;
    }

    function invalidate() {
        if (!pendingRequest)
            return false;
        _resolve(pendingRequest, false);
        return true;
    }

    function _resolve(request, approved) {
        if (pendingRequest !== request)
            return false;
        expiryTimer.stop();
        usedHandles[request.handle] = true;
        usedConnections[request.connectionId] = true;
        pendingRequest = null;
        brokerDecision(request.handle, approved === true);
        if (approved === true) {
            if (request.action === "fake.capture_named_output")
                fakeCaptureApproved(request);
            else if (request.action === "capture.named_output")
                captureApproved(request);
            else if (request.action === "brightness.set_named_monitor")
                brightnessApproved(request);
            else
                fakeActionApproved(request);
        }
        return true;
    }

}
