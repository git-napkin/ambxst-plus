import QtQml
import Quickshell.Hyprland
import Quickshell.Wayland
import "../../services/MonitorGeometry.js" as MonitorGeometry

QtObject {
    id: root

    property var windowData: null

    readonly property var toplevel: {
        return MonitorGeometry.toplevelForWindow(windowData, Hyprland.toplevels.values, ToplevelManager.toplevels.values);
    }
}
