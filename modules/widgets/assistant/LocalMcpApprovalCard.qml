import QtQuick
import QtQuick.Layouts
import qs.modules.theme
import qs.modules.components
import qs.config

StyledRect {
    id: root

    property var consentController: null
    property var request: consentController ? consentController.pendingRequest : null
    property string focusedAction: "reject"
    property bool previewLoaded: false
    property string previewCaptureId: ""
    onRequestChanged: {
        previewLoaded = false;
        previewCaptureId = "";
    }
    visible: request !== null
    focus: visible
    Keys.enabled: visible
    Keys.onLeftPressed: focusedAction = "reject"
    Keys.onRightPressed: focusedAction = "approve"
    Keys.onReturnPressed: activateFocusedAction()
    Keys.onEnterPressed: activateFocusedAction()
    Keys.onEscapePressed: handleEscapeKey()
    radius: Styling.popupRadius() - 8
    variant: "surface"
    implicitWidth: parent ? parent.width : 240
    implicitHeight: content.implicitHeight + 20

    function approveRequest() {
        if (!request)
            return false;
        return consentController.approve(request.handle);
    }

    function rejectRequest() {
        if (!request)
            return false;
        return consentController.reject(request.handle);
    }

    function handleEscapeKey() {
        return rejectRequest();
    }

    function activateFocusedAction() {
        if (focusedAction === "approve")
            return approveRequest();
        return rejectRequest();
    }

    onVisibleChanged: {
        if (visible) {
            focusedAction = "reject";
            forceActiveFocus();
        }
    }

    Shortcut {
        sequence: "Esc"
        enabled: root.visible
        context: Qt.WindowShortcut
        onActivated: {
            root.handleEscapeKey();
        }
    }

    ColumnLayout {
        id: content
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 10
        spacing: 8

        Text {
            Layout.fillWidth: true
            text: qsTr("Local MCP request")
            color: Colors.overSurface
            font.family: Config.theme.font
            font.pixelSize: Styling.fontSize(-1)
            font.weight: Font.Medium
        }

        Item {
            Layout.fillWidth: true
            Layout.preferredHeight: root.request && root.request.action === "click.named_output" ? 180 : 0
            visible: root.request && root.request.action === "click.named_output"
            clip: true
            Image {
                id: capturePreview
                anchors.centerIn: parent
                width: Math.min(parent.width, 320)
                height: Math.min(parent.height, 170)
                fillMode: Image.PreserveAspectFit
                cache: false
                source: root.request && root.request.action === "click.named_output"
                    ? "data:image/png;base64," + root.request.previewData : ""
                onStatusChanged: {
                    root.previewLoaded = status === Image.Ready && root.request
                        && root.request.action === "click.named_output"
                        && sourceSize.width === root.request.width
                        && sourceSize.height === root.request.height;
                    root.previewCaptureId = root.previewLoaded ? root.request.captureId : "";
                }
            }
            Rectangle {
                visible: root.previewLoaded
                width: 14
                height: 14
                radius: 7
                color: "#e53935"
                border.color: "white"
                border.width: 2
                x: root.request ? capturePreview.x + (capturePreview.width - Math.min(capturePreview.width,
                    capturePreview.height * root.request.width / root.request.height)) / 2
                    + (root.request.x / root.request.width)
                        * Math.min(capturePreview.width, capturePreview.height
                            * root.request.width / root.request.height) - width / 2 : 0
                y: root.request ? capturePreview.y + (capturePreview.height - Math.min(capturePreview.height,
                    capturePreview.width * root.request.height / root.request.width)) / 2
                    + (root.request.y / root.request.height)
                        * Math.min(capturePreview.height, capturePreview.width
                            * root.request.height / root.request.width) - height / 2 : 0
            }
            Text {
                anchors.centerIn: parent
                visible: !root.previewLoaded
                text: qsTr("Loading local capture preview…")
                color: Colors.outline
                font.family: Config.theme.font
                font.pixelSize: Styling.fontSize(-3)
            }
        }

        Text {
            Layout.fillWidth: true
            text: root.request ? root.request.peerLabel : ""
            color: Colors.outline
            font.family: Config.theme.monoFont
            font.pixelSize: Styling.fontSize(-3)
            wrapMode: Text.Wrap
        }

        Text {
            Layout.fillWidth: true
            text: root.request
                ? qsTr("Expires at %1").arg(new Date(root.request.expiresAt).toLocaleTimeString())
                : ""
            color: Colors.outline
            font.family: Config.theme.monoFont
            font.pixelSize: Styling.fontSize(-3)
        }

        Text {
            Layout.fillWidth: true
            text: root.request
                ? (["fake.capture_named_output", "capture.named_output"].includes(root.request.action)
                    ? qsTr("Allow the app to capture %1 (%2 × %3) once? The result will go to this local connection.")
                        .arg(root.request.target)
                        .arg(root.request.geometry.width)
                        .arg(root.request.geometry.height)
                    : (root.request.action === "click.named_output"
                        ? (root.request.adapterEnrolled
                            ? qsTr("Approve one left click on %1 at captured image pixel (%2, %3)? The app checks a fresh capture immediately before clicking; capture and input cannot be atomic.")
                                .arg(root.request.target).arg(root.request.x).arg(root.request.y)
                            : qsTr("Enroll this local process session for later click requests on %1? No click will happen now. UID/PID identifies the process session, not its executable; every later click needs its own approval.")
                                .arg(root.request.target))
                        : qsTr("Set brightness to %1% on %2?")
                            .arg(root.request.value).arg(root.request.target)))
                : ""
            color: Colors.overSurface
            font.family: Config.theme.font
            font.pixelSize: Styling.fontSize(-2)
            wrapMode: Text.Wrap
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Item { Layout.fillWidth: true }

            StyledRect {
                id: rejectButton
                variant: "error"
                radius: Styling.radius(-4)
                implicitHeight: 30
                implicitWidth: rejectText.implicitWidth + 20
                scale: rejectMouse.pressed ? 0.96 : 1

                Rectangle {
                    anchors.fill: parent
                    radius: parent.radius
                    color: Styling.tint(Colors.overError, Styling.hoverAlpha)
                    visible: root.focusedAction === "reject"
                }

                Text {
                    id: rejectText
                    anchors.centerIn: parent
                    text: qsTr("Reject")
                    color: Colors.overError
                    font.family: Config.theme.font
                    font.pixelSize: Styling.fontSize(-2)
                }

                MouseArea {
                    id: rejectMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onEntered: root.focusedAction = "reject"
                    onClicked: root.rejectRequest()
                }
            }

            StyledRect {
                id: approveButton
                variant: "primary"
                radius: Styling.radius(-4)
                implicitHeight: 30
                implicitWidth: approveText.implicitWidth + 20
                scale: approveMouse.pressed ? 0.96 : 1

                Rectangle {
                    anchors.fill: parent
                    radius: parent.radius
                    color: Styling.tint(Colors.overPrimary, Styling.hoverAlpha)
                    visible: root.focusedAction === "approve"
                }

                Text {
                    id: approveText
                    anchors.centerIn: parent
                    text: root.request && root.request.action === "click.named_output"
                        ? (root.request.adapterEnrolled ? qsTr("Approve one click") : qsTr("Enroll adapter"))
                        : qsTr("Approve once")
                    color: Colors.overPrimary
                    font.family: Config.theme.font
                    font.pixelSize: Styling.fontSize(-2)
                }

                MouseArea {
                    id: approveMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onEntered: root.focusedAction = "approve"
                    onClicked: root.approveRequest()
                }
            }
        }
    }
}
