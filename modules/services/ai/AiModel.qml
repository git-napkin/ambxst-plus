import QtQuick

QtObject {
    required property string name
    property string icon: ""
    property string description: ""
    required property string endpoint
    required property string model
    required property string provider // "openai", "openrouter", "custom"
    property bool requires_key: false
    property string key_id: ""
    property string client_id: ""
    property string subject: ""
    property bool accepts_images: true
    property string key_get_link: ""
    property string key_get_description: ""
    property string api_format: "" // Legacy compat
    property string customCurlTemplate: "" // For custom providers: full curl command template
    property var inputModalities
}
