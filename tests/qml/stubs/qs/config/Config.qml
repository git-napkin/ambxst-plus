pragma Singleton
import QtQml

QtObject {
    readonly property var theme: QtObject {
        property string font: "Sans"
        property string monoFont: "Monospace"
    }
}
