import QtQuick

Rectangle {
    property string variant: "surface"
    property real scale: 1
    color: variant === "error" ? "firebrick"
        : variant === "primary" ? "steelblue" : "dimgray"
}
