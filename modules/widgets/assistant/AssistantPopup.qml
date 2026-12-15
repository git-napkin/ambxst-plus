import QtQuick
import QtQuick.Controls
import QtQuick.Effects
import Quickshell
import Quickshell.Wayland
import qs.modules.globals
import qs.modules.theme
import qs.modules.services
import qs.modules.components
import qs.modules.sidebar
import qs.modules.widgets.assistant
import qs.config

PanelWindow {
    id: assistantPopup

    anchors {
        top: true
        bottom: true
        left: true
        right: true
    }

    color: "transparent"

    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.namespace: "ambxst+:assistant"
    WlrLayershell.keyboardFocus: assistantOpen && !ComputerUse.sessionActive ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

    readonly property var screenVisibilities: Visibilities.getForScreen(screen.name)
    readonly property bool assistantOpen: screenVisibilities ? screenVisibilities.assistant : false

    readonly property int overlayWidth: Math.min(Config.ai.overlayWidth || 640, width - 48)
    readonly property string overlayAnchor: Config.ai.overlayAnchor || "top"
    readonly property int overlayOffsetX: Config.ai.overlayOffsetX || 0
    readonly property int overlayOffsetY: Config.ai.overlayOffsetY || 0
    readonly property bool overlayFromBottom: overlayAnchor === "bottom"
    readonly property int overlayMargin: 24
    readonly property int barHeight: bar.implicitHeight
    readonly property int maxBodyHeight: Math.round(height * 0.6) - 56
    readonly property int stackGap: (localMcpCard.visible || mcpSessionCard.visible || idleList.visible || transcript.visible) ? 8 : 0

    visible: assistantOpen && !ComputerUse.sessionActive
    exclusionMode: ExclusionMode.Ignore
    property bool restoringAfterComputerUse: false
    property string localMcpHandoffHandle: ""
    property string localMcpCaptureHandoffHandle: ""

    Connections {
        target: LocalMcpConsent
        function onCaptureOverlayHandoffRequested(handle, target) {
            if (assistantPopup.screen.name !== target)
                return;
            assistantPopup.localMcpCaptureHandoffHandle = handle;
            if (assistantPopup.assistantOpen)
                Visibilities.setActiveModule("");
            else
                Qt.callLater(assistantPopup.reportLocalMcpCaptureOverlayState);
        }
        function onClickOverlayHandoffRequested(handle, target) {
            if (assistantPopup.screen.name !== target)
                return;
            assistantPopup.localMcpHandoffHandle = handle;
            if (assistantPopup.assistantOpen)
                Visibilities.setActiveModule("");
            else
                Qt.callLater(assistantPopup.reportLocalMcpOverlayState);
        }
    }

    function reportLocalMcpOverlayState() {
        if (!localMcpHandoffHandle)
            return;
        const handle = localMcpHandoffHandle;
        const hidden = !assistantOpen && !visible;
        localMcpHandoffHandle = "";
        LocalMcpConsent.clickOverlayHandoffComplete(handle, screen.name, hidden);
    }

    function reportLocalMcpCaptureOverlayState() {
        if (!localMcpCaptureHandoffHandle)
            return;
        const handle = localMcpCaptureHandoffHandle;
        const hidden = !assistantOpen && !visible;
        localMcpCaptureHandoffHandle = "";
        LocalMcpConsent.captureOverlayHandoffComplete(handle, screen.name, hidden);
    }

    onVisibleChanged: {
        if (!visible && localMcpHandoffHandle)
            Qt.callLater(reportLocalMcpOverlayState);
        if (!visible && localMcpCaptureHandoffHandle)
            Qt.callLater(reportLocalMcpCaptureOverlayState);
    }

    mask: Region {
        item: assistantOpen && !ComputerUse.sessionActive ? fullMask : emptyMask
    }

    Item {
        id: fullMask
        anchors.fill: parent
    }

    Item {
        id: emptyMask
        width: 0
        height: 0
    }

    FocusGrab {
        id: focusGrab
        windows: [assistantPopup]
        active: assistantOpen && !ComputerUse.sessionActive && !assistantPopup.restoringAfterComputerUse

        onCleared: {
            if (assistantPopup.restoringAfterComputerUse)
                return;
            Qt.callLater(() => {
                if (assistantOpen)
                    Visibilities.setActiveModule("");
            });
        }
    }

    Rectangle {
        id: backdrop
        anchors.fill: parent
        color: Colors.scrim
        opacity: assistantOpen && !ComputerUse.sessionActive && (Config.ai.showScrim ?? true) ? 0.5 : 0

        Behavior on opacity {
            enabled: Config.animDuration > 0
            NumberAnimation {
                duration: Config.animDuration
                easing.type: Styling.animEasingOut
            }
        }

        MouseArea {
            anchors.fill: parent
            onClicked: Visibilities.setActiveModule("")
        }
    }

    Item {
        id: mainContainer
        focus: assistantOpen && !ComputerUse.sessionActive
        // PanelWindow is not an Item — Keys must live on a child Item.
        Keys.enabled: assistantOpen && !ComputerUse.sessionActive
        Keys.priority: Keys.BeforeItem
        Keys.onPressed: event => {
            if (AxctlService.forwardBoundKey(event))
                event.accepted = true;
        }
        width: assistantPopup.overlayWidth
        height: bar.height + body.height + assistantPopup.stackGap
        x: {
            const next = Math.round((assistantPopup.width - width) / 2 + assistantPopup.overlayOffsetX);
            return Math.max(8, Math.min(assistantPopup.width - width - 8, next));
        }
        y: {
            const h = height;
            const oy = assistantPopup.overlayOffsetY;
            const margin = assistantPopup.overlayMargin;
            let next;
            if (assistantPopup.overlayAnchor === "bottom")
                next = assistantPopup.height - h - margin + oy;
            else if (assistantPopup.overlayAnchor === "center")
                next = (assistantPopup.height - h) / 2 + oy;
            else
                next = margin + oy;
            return Math.round(Math.max(8, Math.min(assistantPopup.height - h - 8, next)));
        }

        opacity: assistantOpen && !ComputerUse.sessionActive ? 1 : 0
        scale: assistantOpen && !ComputerUse.sessionActive ? 1 : 0.96
        transformOrigin: assistantPopup.overlayFromBottom ? Item.Bottom : Item.Top

        Behavior on opacity {
            enabled: Config.animDuration > 0
            NumberAnimation {
                duration: Config.animDuration
                easing.type: Styling.animEasingOut
            }
        }

        Behavior on scale {
            enabled: Config.animDuration > 0
            NumberAnimation {
                duration: Config.animDuration
                easing.type: Styling.animEasingOut
            }
        }

        AssistantBar {
            id: bar
            y: assistantPopup.overlayFromBottom ? parent.height - height : 0
            anchors.horizontalCenter: parent.horizontalCenter
            width: parent.width
            implicitHeight: 52
            idleOpen: idleList.visible
            idleSelected: idleList.selectedIndex
            onOpenModelSelector: modelSelector.open()
            onRequestClose: Visibilities.setActiveModule("")
            onIdleActivate: idleList.activateSelected()
            onIdleMove: delta => idleList.moveSelection(delta)
        }

        Item {
            id: body
            y: assistantPopup.overlayFromBottom ? bar.y - height - assistantPopup.stackGap : bar.height + assistantPopup.stackGap
            anchors.horizontalCenter: parent.horizontalCenter
            width: parent.width
            height: (mcpSessionCard.visible ? mcpSessionCard.implicitHeight + 8 : 0)
                + (localMcpCard.visible ? localMcpCard.implicitHeight + 8 : 0)
                + (idleList.visible ? idleList.implicitHeight : (transcript.visible ? transcript.height : 0))

            LocalMcpSessionCard {
                id: mcpSessionCard
                anchors.top: parent.top
                width: parent.width
            }

            LocalMcpApprovalCard {
                id: localMcpCard
                anchors.top: mcpSessionCard.bottom
                anchors.topMargin: 8
                width: parent.width
                consentController: LocalMcpConsent
            }

            AssistantIdleList {
                id: idleList
                anchors.top: parent.top
                y: (mcpSessionCard.visible ? mcpSessionCard.implicitHeight + 8 : 0)
                    + (localMcpCard.visible ? localMcpCard.implicitHeight + 8 : 0)
                width: parent.width
                visible: !localMcpCard.visible && Ai.currentChat.length === 0 && !Ai.isLoading && implicitHeight > 0
                filterText: bar.inputText
                onActivated: item => bar.activateIdle(item)
            }

            AssistantTranscript {
                id: transcript
                anchors.top: parent.top
                y: (mcpSessionCard.visible ? mcpSessionCard.implicitHeight + 8 : 0)
                    + (localMcpCard.visible ? localMcpCard.implicitHeight + 8 : 0)
                width: parent.width
                height: Math.min(contentHeight, assistantPopup.maxBodyHeight)
                visible: Ai.currentChat.length > 0 || Ai.isLoading
            }
        }
    }

    // Full-window parent so the picker can center/clamp without clipping
    // through the short bar+body stack (mainContainer).
    ModelSelectorPopup {
        id: modelSelector
    }

    Connections {
        target: Ai
        function onModelSelectionRequested() {
            modelSelector.open();
        }
    }

    Connections {
        target: LocalMcpConsent
        function onPendingRequestChanged() {
            if (LocalMcpConsent.pendingRequest && !assistantPopup.assistantOpen)
                Qt.callLater(() => Visibilities.setActiveModule("assistant"));
        }
    }

    onAssistantOpenChanged: {
        if (!assistantOpen)
            LocalMcpConsent.popupDismissed();
        if (assistantOpen && !ComputerUse.sessionActive) {
            Qt.callLater(() => {
                if (LocalMcpConsent.pendingRequest)
                    localMcpCard.forceActiveFocus();
                else
                    bar.focusInput();
            });
        }
    }

    Connections {
        target: ComputerUse
        function onSessionActiveChanged() {
            if (assistantOpen && !ComputerUse.sessionActive) {
                assistantPopup.restoringAfterComputerUse = true;
                restoreGrabTimer.restart();
                Qt.callLater(() => bar.focusInput());
            }
        }
    }

    Timer {
        id: restoreGrabTimer
        interval: 120
        repeat: false
        onTriggered: assistantPopup.restoringAfterComputerUse = false
    }

    Component.onCompleted: {
        if (assistantOpen && !ComputerUse.sessionActive)
            bar.focusInput();
    }

    Shortcut {
        sequence: "Ctrl+N"
        enabled: assistantOpen && !ComputerUse.sessionActive
        onActivated: Ai.createNewChat()
    }

    Shortcut {
        sequence: "Ctrl+R"
        enabled: assistantOpen && !ComputerUse.sessionActive
        onActivated: Ai.regenerateLast()
    }
}
