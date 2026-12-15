import QtQuick
import QtQuick.Window
import QtTest
import "../../modules/services" as Services
import "../../modules/widgets/assistant" as Assistant
import "../../modules/services/LocalMcpCaptureReference.js" as CaptureReference

TestCase {
    id: root
    name: "LocalMcpApprovalCard"
    when: windowShown

    property real fakeNow: 100000
    property var appContext: ({
        sessionId: "app-session-test",
        locked: false,
        target: "DP-test",
        targetRevision: 4,
        generation: 2,
        brightnessIdentity: "DP-test|model|4|100",
        captureReferenceId: "a".repeat(32),
        outputGeometry: ({ captureWidth: 1920, captureHeight: 1080 })
    })

    Services.LocalMcpConsentController {
        id: consent
        enabled: true
        contextProvider: () => root.appContext
        clock: () => root.fakeNow
    }

    Window {
        id: testWindow
        visible: true
        width: 480
        height: 300

        Assistant.LocalMcpApprovalCard {
            id: card
            anchors.top: parent.top
            width: 420
            consentController: consent
        }
    }

    QtObject {
        id: fakeBackend
        property var actions: []
        property var captures: []
        function apply(request) {
            actions = actions.concat([{
                action: request.action,
                target: request.target,
                value: request.value
            }]);
        }
        function capture(request) {
            captures = captures.concat([{
                output: request.target,
                width: request.geometry.width,
                height: request.geometry.height,
                result: "fake-image-bytes"
            }]);
        }
    }

    SignalSpy {
        id: decisionSpy
        target: consent
        signalName: "brokerDecision"
    }

    SignalSpy {
        id: captureApprovalSpy
        target: consent
        signalName: "captureApproved"
    }

    SignalSpy {
        id: brightnessApprovalSpy
        target: consent
        signalName: "brightnessApproved"
    }

    SignalSpy {
        id: sessionStopSpy
        target: consent
        signalName: "sessionStopRequested"
    }

    Connections {
        target: consent
        function onFakeActionApproved(request) {
            fakeBackend.apply(request);
        }
        function onFakeCaptureApproved(request) {
            fakeBackend.capture(request);
        }
        function onCaptureApproved(request) {
            fakeBackend.capture(request);
        }
    }

    function init() {
        consent.invalidate();
        consent.enrolledAdapter = null;
        consent.usedHandles = ({});
        consent.usedConnections = ({});
        consent.enabled = true;
        consent.expiryTimerIntervalOverride = -1;
        fakeBackend.actions = [];
        fakeBackend.captures = [];
        decisionSpy.clear();
        captureApprovalSpy.clear();
        brightnessApprovalSpy.clear();
        sessionStopSpy.clear();
        fakeNow = 100000;
        appContext = ({
            sessionId: "app-session-test",
            locked: false,
            target: "DP-test",
            targetRevision: 4,
            generation: 2,
            brightnessIdentity: "DP-test|model|4|100",
            captureReferenceId: "a".repeat(32),
            outputGeometry: ({ captureWidth: 1920, captureHeight: 1080 })
        });
    }

    function brokerRequest(handle, connectionId, expiresAt) {
        return {
            handle: handle || "A".repeat(43),
            connectionId: connectionId || "B".repeat(43),
            peerUid: 1000,
            peerPid: 4321,
            peerStart: 12345,
            action: "fake.set_brightness",
            value: 65,
            target: "DP-test",
            targetRevision: 4,
            expiresAt: expiresAt === undefined ? fakeNow + 20000 : expiresAt
        };
    }

    function captureRequest(handle, connectionId, expiresAt) {
        const request = brokerRequest(handle, connectionId, expiresAt);
        request.action = "fake.capture_named_output";
        request.captureId = "a".repeat(32);
        delete request.value;
        request.geometry = { width: 1920, height: 1080 };
        return request;
    }

    function clickRequest(handle, connectionId, expiresAt) {
        const request = brokerRequest(handle, connectionId, expiresAt);
        request.action = "click.named_output";
        request.captureId = root.appContext.captureReferenceId;
        request.x = 321;
        request.y = 123;
        request.width = 1920;
        request.height = 1080;
        request.previewData = "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAEUlEQVR4nGNQckn7D8IMMAYAOywHLRVsNsgAAAAASUVORK5CYII=";
        delete request.value;
        return request;
    }

    function appCaptureRequest(handle, connectionId, expiresAt) {
        const request = captureRequest(handle, connectionId, expiresAt);
        request.action = "capture.named_output";
        return request;
    }

    function appBrightnessRequest(handle, connectionId, expiresAt) {
        return { handle: handle || "G".repeat(43),
            connectionId: connectionId || "H".repeat(43), peerUid: 1000, peerPid: 4321,
            peerStart: 12345,
            action: "brightness.set_named_monitor", value: 73,
            monitorIdentity: "DP-test|model|4|100", target: "DP-test",
            targetRevision: 4, expiresAt: expiresAt || fakeNow + 10000 };
    }

    function test_captureReferenceRequiresCompletedLatestLiveCaptureAndStoresMetadataOnly() {
        const outputIdentity = '["DP-test","1","serial","make","model"]';
        const binding = {
            action: "capture.named_output", phase: "complete", captureAttemptGeneration: 7,
            sessionId: appContext.sessionId, generation: appContext.generation,
            target: appContext.target, targetRevision: appContext.targetRevision,
            outputIdentity: outputIdentity, width: 1920, height: 1080,
            expiresAt: fakeNow + 10000, imageBase64: "must-not-be-retained"
        };
        const current = {
            locked: false, sessionId: appContext.sessionId, generation: appContext.generation,
            target: appContext.target, targetRevision: appContext.targetRevision,
            outputIdentity: outputIdentity,
            outputGeometry: ({ captureWidth: 1920, captureHeight: 1080 })
        };
        const reference = CaptureReference.commit(binding, true, 7, current, fakeNow,
            15000, "a".repeat(32));
        verify(reference !== null);
        compare(reference.reference, "a".repeat(32));
        compare(reference.sessionId, appContext.sessionId);
        compare(reference.target, "DP-test");
        compare(reference.targetRevision, 4);
        compare(reference.outputIdentity, outputIdentity);
        compare(reference.width, 1920);
        compare(reference.height, 1080);
        verify(!Object.prototype.hasOwnProperty.call(reference, "imageBase64"));
        verify(CaptureReference.matches(reference, current, fakeNow + 14999));
        verify(!CaptureReference.matches(reference, current, fakeNow + 15000));
    }

    function test_captureReferenceRejectsFailedReplacementAndStaleOutput() {
        const outputIdentity = "display identity A";
        const binding = {
            action: "capture.named_output", phase: "complete", captureAttemptGeneration: 3,
            sessionId: "app-session-test", generation: 2, target: "DP-test",
            targetRevision: 4, outputIdentity: outputIdentity, width: 1920, height: 1080,
            expiresAt: fakeNow + 10000
        };
        const current = {
            locked: false, sessionId: "app-session-test", generation: 2,
            target: "DP-test", targetRevision: 4, outputIdentity: outputIdentity,
            outputGeometry: ({ captureWidth: 1920, captureHeight: 1080 })
        };
        verify(CaptureReference.commit(binding, false, 3, current, fakeNow,
            15000, "b".repeat(32)) === null);
        verify(CaptureReference.commit(binding, true, 4, current, fakeNow,
            15000, "b".repeat(32)) === null);
        binding.phase = "capturing";
        verify(CaptureReference.commit(binding, true, 3, current, fakeNow,
            15000, "b".repeat(32)) === null);
        binding.phase = "complete";
        const reference = CaptureReference.commit(binding, true, 3, current, fakeNow,
            15000, "b".repeat(32));
        verify(reference !== null);
        const changedIdentity = Object.assign({}, current, { outputIdentity: "display identity B" });
        verify(!CaptureReference.matches(reference, changedIdentity, fakeNow));
        const changedGeometry = Object.assign({}, current, {
            outputGeometry: ({ captureWidth: 1600, captureHeight: 900 })
        });
        verify(!CaptureReference.matches(reference, changedGeometry, fakeNow));
        const changedRevision = Object.assign({}, current, { targetRevision: 5 });
        verify(!CaptureReference.matches(reference, changedRevision, fakeNow));
        const stopped = Object.assign({}, current, { sessionId: "", generation: 3 });
        verify(!CaptureReference.matches(reference, stopped, fakeNow));
        const locked = Object.assign({}, current, { locked: true });
        verify(!CaptureReference.matches(reference, locked, fakeNow));
        verify(CaptureReference.commit(binding, true, 3, current, fakeNow,
            15000, "not-opaque") === null);
    }

    function test_brokerCompletionCommitsOnlySuccessfulCurrentCapture() {
        const outputIdentity = "synthetic-output-identity";
        const binding = {
            handle: "synthetic-capture-handle", action: "capture.named_output",
            phase: "complete", captureAttemptGeneration: 7,
            sessionId: appContext.sessionId, generation: appContext.generation,
            target: appContext.target, targetRevision: appContext.targetRevision,
            outputIdentity: outputIdentity, width: 1920, height: 1080
        };
        const current = {
            locked: false, sessionId: binding.sessionId, generation: binding.generation,
            target: binding.target, targetRevision: binding.targetRevision,
            outputIdentity: outputIdentity, outputGeometry: appContext.outputGeometry
        };
        const success = CaptureReference.complete(binding, {
            type: "complete", handle: binding.handle, success: true, captureId: "c".repeat(32)
        }, 7, current, fakeNow, 15000, "c".repeat(32));
        verify(success.handled);
        verify(success.reference !== null);
        compare(success.reference.reference, "c".repeat(32));
        verify(!success.clear);

        const canceled = CaptureReference.complete(binding, {
            type: "complete", handle: binding.handle, success: false, captureId: "d".repeat(32)
        }, 7, current, fakeNow, 15000, "d".repeat(32));
        verify(canceled.handled);
        verify(canceled.reference === null);
        verify(canceled.clear);

        const staleContext = Object.assign({}, current, { targetRevision: 5 });
        const stale = CaptureReference.complete(binding, {
            type: "complete", handle: binding.handle, success: true, captureId: "e".repeat(32)
        }, 7, staleContext, fakeNow, 15000, "e".repeat(32));
        verify(stale.handled);
        verify(stale.reference === null);
        verify(stale.clear);
    }

    function test_brightness_requires_exact_target_identity_and_approval() {
        verify(consent.receiveBrokerRequest(appBrightnessRequest()))
        compare(consent.pendingRequest.target, "DP-test")
        compare(consent.pendingRequest.value, 73)
        compare(consent.pendingRequest.monitorIdentity, "DP-test|model|4|100")
        verify(consent.approve(consent.pendingRequest.handle))
        compare(brightnessApprovalSpy.count, 1)
        compare(brightnessApprovalSpy.signalArguments[0][0].value, 73)
        verify(!consent.receiveBrokerRequest(appBrightnessRequest()))
        appContext.brightnessIdentity = "DP-test|different-bus|8|100"
        verify(!consent.receiveBrokerRequest(appBrightnessRequest("K".repeat(43), "L".repeat(43))))
    }

    function test_localMcpClickEnrollmentIsExplicitAndCaptureBound() {
        const first = clickRequest("M".repeat(43), "N".repeat(43));
        verify(consent.receiveBrokerRequest(first));
        compare(consent.pendingRequest.captureId, root.appContext.captureReferenceId);
        compare(consent.pendingRequest.x, 321);
        compare(consent.pendingRequest.y, 123);
        verify(!consent.pendingRequest.adapterEnrolled);
        verify(consent.approveEnrollment(first.handle));
        compare(decisionSpy.count, 1);
        compare(decisionSpy.signalArguments[0][1], false);
        compare(fakeBackend.actions.length, 0);
        compare(consent.enrolledAdapter.uid, 1000);
        compare(consent.enrolledAdapter.pid, 4321);
        compare(consent.enrolledAdapter.start, 12345);

        const next = clickRequest("O".repeat(43), "P".repeat(43));
        verify(consent.receiveBrokerRequest(next));
        verify(consent.pendingRequest.adapterEnrolled);
        verify(consent.approve(next.handle));

        const other = clickRequest("Q".repeat(43), "R".repeat(43));
        other.peerPid++;
        verify(!consent.receiveBrokerRequest(other));
    }

    function test_localMcpClickRejectsStaleCaptureAndOutOfBoundsCoordinates() {
        const changedCapture = clickRequest("S".repeat(43), "T".repeat(43));
        changedCapture.captureId = "b".repeat(32);
        verify(!consent.receiveBrokerRequest(changedCapture));

        const outside = clickRequest("U".repeat(43), "V".repeat(43));
        outside.x = outside.width;
        verify(!consent.receiveBrokerRequest(outside));

        const staleBeforeApproval = clickRequest("W".repeat(43), "X".repeat(43));
        verify(consent.receiveBrokerRequest(staleBeforeApproval));
        root.appContext = Object.assign({}, root.appContext,
            { captureReferenceId: "d".repeat(32) });
        verify(!consent.approve(staleBeforeApproval.handle));
        verify(!consent.pendingRequest);
    }

    function test_brightness_lock_revokes_pending_request() {
        verify(consent.receiveBrokerRequest(appBrightnessRequest()))
        verify(consent.appLockChanged(true))
        compare(decisionSpy.signalArguments[0][1], false)
        compare(brightnessApprovalSpy.count, 0)
    }

    function test_fakeBrokerRequestFlowsThroughVisibleCardToFakeAction() {
        verify(consent.receiveBrokerRequest(brokerRequest()))
        compare(card.request, consent.pendingRequest)
        verify(card.request !== null)
        tryCompare(card, "visible", true)
        compare(card.request.peerLabel, "Local process session (UID 1000, PID 4321, start 12345)")
        compare(card.request.action, "fake.set_brightness")
        compare(card.request.target, "DP-test")
        compare(card.request.value, 65)

        verify(card.approveRequest())
        compare(consent.pendingRequest, null)
        compare(decisionSpy.count, 1)
        compare(decisionSpy.signalArguments[0][0], "A".repeat(43))
        compare(decisionSpy.signalArguments[0][1], true)
        compare(fakeBackend.actions.length, 1)
        compare(fakeBackend.captures.length, 0)
        compare(fakeBackend.actions[0].action, "fake.set_brightness")
        compare(fakeBackend.actions[0].target, "DP-test")
        compare(fakeBackend.actions[0].value, 65)

        verify(!consent.receiveBrokerRequest(brokerRequest()))
        compare(fakeBackend.actions.length, 1)
    }

    function test_namedOutputCaptureFlowsThroughVisibleConsentToFakeCapture() {
        verify(consent.receiveBrokerRequest(captureRequest()))
        compare(card.request, consent.pendingRequest)
        tryCompare(card, "visible", true)
        compare(card.request.action, "fake.capture_named_output")
        compare(card.request.target, "DP-test")
        compare(card.request.geometry.width, 1920)
        compare(card.request.geometry.height, 1080)

        verify(card.approveRequest())

        compare(consent.pendingRequest, null)
        compare(decisionSpy.signalArguments[0][1], true)
        compare(fakeBackend.actions.length, 0)
        compare(fakeBackend.captures.length, 1)
        compare(fakeBackend.captures[0].output, "DP-test")
        compare(fakeBackend.captures[0].width, 1920)
        compare(fakeBackend.captures[0].height, 1080)
        compare(fakeBackend.captures[0].result, "fake-image-bytes")
    }

    function test_appOwnedCaptureActionIsDispatchedOnlyAfterApproval() {
        verify(consent.receiveBrokerRequest(appCaptureRequest()))
        tryCompare(card, "visible", true)
        compare(card.request.action, "capture.named_output")
        verify(card.approveRequest())

        compare(captureApprovalSpy.count, 1)
        compare(decisionSpy.signalArguments[0][1], true)
        compare(fakeBackend.captures.length, 1)
        compare(fakeBackend.captures[0].output, "DP-test")
        compare(fakeBackend.captures[0].width, 1920)
        compare(fakeBackend.captures[0].height, 1080)
    }

    function test_appOwnedCaptureRechecksLockAndGenerationBeforeDispatch() {
        verify(consent.receiveBrokerRequest(appCaptureRequest()))
        appContext.locked = true
        verify(!card.approveRequest())
        compare(decisionSpy.signalArguments[0][1], false)
        compare(captureApprovalSpy.count, 0)
        compare(fakeBackend.captures.length, 0)

        appContext.locked = false
        verify(consent.receiveBrokerRequest(appCaptureRequest("C".repeat(43), "D".repeat(43))))
        appContext.generation += 1
        verify(!card.approveRequest())
        compare(decisionSpy.signalArguments[1][1], false)
        compare(captureApprovalSpy.count, 0)
        compare(fakeBackend.captures.length, 0)
    }

    function test_lockInvalidatesPendingCaptureAndRequestsSessionStop() {
        verify(consent.receiveBrokerRequest(appCaptureRequest()))
        verify(consent.appLockChanged(true))

        compare(sessionStopSpy.count, 1)
        compare(decisionSpy.signalArguments[0][1], false)
        compare(captureApprovalSpy.count, 0)
        compare(fakeBackend.captures.length, 0)
    }

    function test_deniedNamedOutputCaptureHasNoFakeCapture() {
        verify(consent.receiveBrokerRequest(captureRequest()))
        verify(card.rejectRequest())

        compare(decisionSpy.signalArguments[0][1], false)
        compare(fakeBackend.captures.length, 0)
    }

    function test_staleCaptureTargetGeometryDeniesWithoutCapture() {
        verify(consent.receiveBrokerRequest(captureRequest()))
        appContext.outputGeometry.captureWidth = 1600

        verify(!card.approveRequest())

        compare(decisionSpy.signalArguments[0][1], false)
        compare(fakeBackend.captures.length, 0)
    }

    function test_disabledControllerDeniesNamedOutputCapture() {
        verify(consent.receiveBrokerRequest(captureRequest()))
        consent.enabled = false

        verify(!consent.approve("A".repeat(43)))
        compare(decisionSpy.signalArguments[0][1], false)
        compare(fakeBackend.captures.length, 0)
        consent.enabled = true
    }

    function test_captureRequestRejectsPathsAndUnboundedGeometry() {
        const withPath = captureRequest()
        withPath.path = "/tmp/screen.png"
        verify(!consent.receiveBrokerRequest(withPath))

        const oversized = captureRequest()
        oversized.geometry = { width: 8193, height: 1080 }
        verify(!consent.receiveBrokerRequest(oversized))
        compare(consent.pendingRequest, null)
        compare(fakeBackend.captures.length, 0)
    }

    function test_wrongAgentStyleHandleDoesNotApproveMcpRequest() {
        verify(consent.receiveBrokerRequest(brokerRequest()))
        verify(!consent.approve("agent-call-id-1"))
        verify(consent.pendingRequest !== null)
        compare(fakeBackend.actions.length, 0)
    }

    function test_rejectAndConnectionCloseDenyWithoutFakeAction() {
        verify(consent.receiveBrokerRequest(brokerRequest()))
        verify(card.rejectRequest())
        compare(decisionSpy.signalArguments[0][1], false)
        compare(fakeBackend.actions.length, 0)

        verify(consent.receiveBrokerRequest(brokerRequest("C".repeat(43), "D".repeat(43))))
        verify(consent.connectionClosed("C".repeat(43)))
        compare(decisionSpy.count, 2)
        compare(decisionSpy.signalArguments[1][1], false)
        compare(fakeBackend.actions.length, 0)
    }

    function test_escapeHandlerDismissesVisibleCardAndDenies() {
        verify(consent.receiveBrokerRequest(brokerRequest()))
        tryCompare(card, "visible", true)
        verify(card.handleEscapeKey())

        compare(consent.pendingRequest, null)
        compare(decisionSpy.count, 1)
        compare(decisionSpy.signalArguments[0][1], false)
        compare(fakeBackend.actions.length, 0)
    }

    function test_popupDismissalDeniesWithoutFakeAction() {
        verify(consent.receiveBrokerRequest(brokerRequest()))

        verify(consent.popupDismissed())

        compare(consent.pendingRequest, null)
        compare(decisionSpy.count, 1)
        compare(decisionSpy.signalArguments[0][1], false)
        compare(fakeBackend.actions.length, 0)
    }

    function test_expiryTimerDeniesUsingControlledClock() {
        consent.expiryTimerIntervalOverride = 1
        verify(consent.receiveBrokerRequest(brokerRequest()))
        fakeNow += 20000
        consent.expiryTimer.restart()

        tryCompare(consent, "pendingRequest", null)

        compare(decisionSpy.count, 1)
        compare(decisionSpy.signalArguments[0][1], false)
        compare(fakeBackend.actions.length, 0)
    }

    function test_staleAppSessionAndGenerationDenyWithoutFakeAction() {
        verify(consent.receiveBrokerRequest(brokerRequest()))
        appContext.sessionId = "replacement-session"
        verify(!card.approveRequest())
        compare(decisionSpy.signalArguments[0][1], false)

        verify(consent.receiveBrokerRequest(brokerRequest("C".repeat(43), "D".repeat(43))))
        appContext.generation += 1
        verify(!card.approveRequest())
        compare(decisionSpy.signalArguments[1][1], false)
        compare(fakeBackend.actions.length, 0)
    }

    function test_disablingControllerDeniesPendingRequest() {
        verify(consent.receiveBrokerRequest(brokerRequest()))
        consent.enabled = false

        verify(!consent.approve("A".repeat(43)))
        compare(consent.pendingRequest, null)
        compare(decisionSpy.count, 1)
        compare(decisionSpy.signalArguments[0][1], false)
        compare(fakeBackend.actions.length, 0)
        consent.enabled = true
    }

    function test_appLockInvalidatesPendingRequestImmediately() {
        verify(consent.receiveBrokerRequest(brokerRequest()))
        appContext.locked = true

        verify(consent.appLockChanged(true))

        verify(!consent.approve("A".repeat(43)))
        compare(consent.pendingRequest, null)
        compare(decisionSpy.count, 1)
        compare(decisionSpy.signalArguments[0][1], false)
        compare(fakeBackend.actions.length, 0)
    }

    function test_lockedAppCannotReceiveNewRequest() {
        appContext.locked = true

        verify(!consent.receiveBrokerRequest(brokerRequest()))
        compare(consent.pendingRequest, null)
        compare(fakeBackend.actions.length, 0)
    }

    function test_approvalRechecksFreshLockState() {
        verify(consent.receiveBrokerRequest(brokerRequest()))
        appContext.locked = true

        verify(!consent.approve("A".repeat(43)))
        compare(consent.pendingRequest, null)
        compare(decisionSpy.count, 1)
        compare(decisionSpy.signalArguments[0][1], false)
        compare(fakeBackend.actions.length, 0)
    }

    function test_expiryAndStaleTargetDenyWithoutFakeAction() {
        verify(consent.receiveBrokerRequest(brokerRequest()))
        fakeNow += 20000
        verify(!card.approveRequest())
        compare(fakeBackend.actions.length, 0)

        fakeNow = 100000
        verify(consent.receiveBrokerRequest(brokerRequest("E".repeat(43), "F".repeat(43))))
        appContext.targetRevision += 1
        verify(!card.approveRequest())
        compare(fakeBackend.actions.length, 0)
    }
}
