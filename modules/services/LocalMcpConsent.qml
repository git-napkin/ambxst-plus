pragma Singleton
import QtQuick
import Quickshell
import qs.modules.globals

Singleton {
    id: root

    property alias enabled: controller.enabled
    property alias contextProvider: controller.contextProvider
    property alias pendingRequest: controller.pendingRequest

    signal brokerDecision(var handle, bool approved)
    signal fakeActionApproved(var request)

    LocalMcpConsentController {
        id: controller
        enabled: false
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

    Connections {
        target: GlobalStates
        function onLockscreenVisibleChanged() {
            controller.appLockChanged(GlobalStates.lockscreenVisible);
        }
    }

    function receiveBrokerRequest(payload) {
        return controller.receiveBrokerRequest(payload);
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
        return controller.appLockChanged(locked);
    }
}
