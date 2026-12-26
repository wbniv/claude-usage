import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as QQC2
import org.kde.plasma.plasmoid
import org.kde.plasma.components as PlasmaComponents3
import org.kde.kirigami as Kirigami

ColumnLayout {
    id: fullRoot
    spacing: Kirigami.Units.smallSpacing
    width: implicitWidth
    implicitWidth: Kirigami.Units.gridUnit * 18

    // What is wrong and the one thing that fixes it
    Rectangle {
        Layout.fillWidth: true
        visible: !!root.trouble
        implicitHeight: advice.implicitHeight + 2 * Kirigami.Units.largeSpacing
        radius: 4
        color: "transparent"
        border.color: root.trouble && root.trouble.calm ? "#a9b8c6" : Kirigami.Theme.neutralTextColor
        ColumnLayout {
            id: advice
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: Kirigami.Units.largeSpacing }
            PlasmaComponents3.Label {
                Layout.fillWidth: true
                text: root.trouble ? root.trouble.title : ""
                textFormat: Text.PlainText
                font.bold: true
                wrapMode: Text.WordWrap
            }
            PlasmaComponents3.Label {
                Layout.fillWidth: true
                text: root.trouble ? root.trouble.detail : ""
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap
            }
            PlasmaComponents3.Button {
                visible: !!(root.trouble && root.trouble.button)
                text: root.trouble ? root.trouble.button : ""
                onClicked: root.fix()
            }
        }
    }

    // The links a reading travels through. When all is well only a broken TV link shows.
    Repeater {
        model: root.trouble ? root.trouble.links
             : root.health && root.health.links ? root.health.links.filter(l => l.state === "bad") : []
        RowLayout {
            readonly property var link: modelData
            Layout.fillHeight: false
            Layout.fillWidth: true
            PlasmaComponents3.Label {
                text: ({ok: "✓", bad: "!"})[link.state] || "–"
                color: link.state === "ok" ? Kirigami.Theme.positiveTextColor
                     : link.state === "bad" ? Kirigami.Theme.neutralTextColor : Kirigami.Theme.textColor
                Layout.preferredWidth: Kirigami.Units.gridUnit
            }
            PlasmaComponents3.Label { text: link.name; textFormat: Text.PlainText; Layout.fillWidth: true }
            PlasmaComponents3.Label { text: link.text; textFormat: Text.PlainText; opacity: 0.8 }
        }
    }

    // Status bar
    PlasmaComponents3.Label {
        id: statusLabel
        visible: !root.trouble
        Layout.fillWidth: true
        text: {
            if (!root.usageData) return "No data — waiting for Chrome extension"
            // Real server schema: _anthropic_status (object) + _timestamp (epoch-s).
            const astat = root.usageData._anthropic_status
            if (astat && ((astat.indicator && astat.indicator !== "none") ||
                (astat.claude_ai_component_status && astat.claude_ai_component_status !== "operational")))
                return "⚠ Anthropic service degraded"
            if (root.usageData._timestamp) {
                // KQ-5 (pass-29): clamp ≥ 0 for parity with extension.js BASE-6 —
                // a _timestamp slightly in the future (NTP backstep between scrape
                // and read) shouldn't read as a negative age.
                const ageMin = Math.max(0, Math.round((Date.now() / 1000 - root.usageData._timestamp) / 60))
                return "Updated " + (ageMin < 1 ? "just now" : ageMin + "m ago")
            }
            return ""
        }
        font.pixelSize: 10
        opacity: 0.7
        wrapMode: Text.WordWrap
    }

    Kirigami.Separator { Layout.fillWidth: true; visible: !root.trouble }

    // Meter rows. Old numbers are not shown: the five-hour limit may have reset since.
    Repeater {
        model: root.usageData && !root.trouble ? root.usageData.meters : []

        MeterRow {
            Layout.fillHeight: false
            Layout.fillWidth: true
            meter: modelData
            meterColor: root.pacingColor(modelData,
                                         Plasmoid.configuration.popupColorNormal,
                                         Plasmoid.configuration.popupColorWarning,
                                         Plasmoid.configuration.popupColorCritical)
            barWidth: Plasmoid.configuration.barWidth || 10
            fontFamily: Plasmoid.configuration.popupFontFamily || "monospace"
            fontSize: Plasmoid.configuration.popupFontSize || 10
            timestamp: root.usageData ? (root.usageData._timestamp || 0) : 0
            nowTick: root.nowTick
        }
    }

    Kirigami.Separator { Layout.fillWidth: true }

    // Panel metric selector
    ColumnLayout {
        Layout.fillHeight: false
        spacing: 2
        visible: !root.trouble && root.usageData && root.usageData.meters && root.usageData.meters.length > 1

        PlasmaComponents3.Label {
            text: "Panel metric"
            font.pixelSize: 9
            opacity: 0.6
        }

        Repeater {
            model: root.usageData ? root.usageData.meters : []
            QQC2.RadioButton {
                text: modelData.label
                checked: root.activeMeterIndex === index
                onClicked: {
                    root.activeMeterIndex = index
                    Plasmoid.configuration.panelMetric = modelData.label
                }
                font.pixelSize: 10
            }
        }
    }

    // Open usage page link
    PlasmaComponents3.Label {
        Layout.alignment: Qt.AlignHCenter
        text: "<a href='https://claude.ai/settings/usage'>Open Usage Page</a>"
        font.pixelSize: 10
        onLinkActivated: link => Qt.openUrlExternally(link)
        linkColor: Kirigami.Theme.linkColor
    }

    // Spare height goes below, not between the rows.
    Item { Layout.fillHeight: true }
}
