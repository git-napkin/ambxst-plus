pragma Singleton
import QtQml

QtObject {
    function popupRadius() { return 12; }
    function radius(offset) { return Math.max(0, 6 + offset); }
    function fontSize(offset) { return Math.max(8, 14 + offset); }
    function tint(color, alpha) { return color; }
}
