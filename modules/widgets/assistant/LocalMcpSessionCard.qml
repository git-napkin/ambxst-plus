import QtQuick
import QtQuick.Layouts
import qs.modules.theme
import qs.modules.components
import qs.config
import qs.modules.services

StyledRect {
    id: root

    radius: Styling.popupRadius() - 8
    variant: "surface"
    implicitWidth: parent ? parent.width : 240
    implicitHeight: content.implicitHeight + 20

    ColumnLayout {
        id: content
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 10
        spacing: 8

        Text {
            Layout.fillWidth: true
            text: qsTr("Local MCP consent")
            color: Colors.overSurface
            font.family: Config.theme.font
            font.pixelSize: Styling.fontSize(-1)
            font.weight: Font.Medium
        }

        Text {
            Layout.fillWidth: true
            text: LocalMcpConsent.sessionActive
                ? (LocalMcpConsent.brokerReady
                    ? qsTr("Session active. Each capture needs approval here. Any process under your user may request consent; the UID/PID label does not identify its executable.")
                    : qsTr("Starting private local broker…"))
                : qsTr("Starts a private local socket for an external stdio MCP client. Off by default. Same-user processes are not isolated by socket permissions.")
            color: Colors.outline
            font.family: Config.theme.font
            font.pixelSize: Styling.fontSize(-2)
            wrapMode: Text.Wrap
        }

        RowLayout {
            Layout.fillWidth: true
            Item { Layout.fillWidth: true }
            StyledRect {
                variant: LocalMcpConsent.sessionActive ? "error" : "primary"
                radius: Styling.radius(-4)
                implicitHeight: 30
                implicitWidth: sessionText.implicitWidth + 20
                Text {
                    id: sessionText
                    anchors.centerIn: parent
                    text: LocalMcpConsent.sessionActive ? qsTr("Stop session") : qsTr("Start session")
                    color: LocalMcpConsent.sessionActive ? Colors.overError : Colors.overPrimary
                    font.family: Config.theme.font
                    font.pixelSize: Styling.fontSize(-2)
                }
                MouseArea {
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: LocalMcpConsent.sessionActive
                        ? LocalMcpConsent.stopSession() : LocalMcpConsent.startSession()
                }
            }
        }
    }
}
