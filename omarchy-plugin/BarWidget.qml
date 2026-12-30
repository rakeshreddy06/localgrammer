import QtQuick
import QtQuick.Layouts
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui

BarWidget {
  id: root
  moduleName: "rakesh.localgrammer"
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  property bool popupOpen: false
  readonly property bool opened: popupOpen
  property bool serverOnline: false
  property bool busy: false
  property bool justCopied: false
  property bool autoWatch: true
  property bool hasSuggestion: false
  property string activeMode: "fix"
  property string sourceText: ""
  property string resultText: ""
  property var diffTokens: []
  property int changesCount: 0
  property string errorText: ""
  property string lastCheckedText: ""

  readonly property string helperPath: String(setting("helperPath", "__LOCALGRAMMER_HOME__/localgrammer-check.py"))

  Component.onCompleted: {
    if (autoWatch) {
      checkServerHealth()
      autoWatchProc.running = true
    }
  }

  Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  function close() {
    popupOpen = false
  }

  function open() {
    popupOpen = true
    checkServerHealth()
    runCheck("selection", false)
  }

  function toggle() {
    if (popupOpen) close()
    else open()
  }

  function checkServerHealth() {
    if (healthProc.running) return
    healthProc.command = ["python3", root.helperPath, "--health"]
    healthProc.running = true
  }

  function runCheck(sourceKind, silentAuto) {
    if (busy || checkProc.running) return
    busy = true
    justCopied = false
    if (!silentAuto) errorText = ""
    checkProc.command = [
      "python3",
      root.helperPath,
      "--source", sourceKind,
      "--mode", root.activeMode
    ]
    checkProc.running = true
  }

  function looksLikeProse(text) {
    var s = String(text || "").trim()
    if (s.length < 12 || s.length > 1200) return false
    if (s.indexOf("http://") === 0 || s.indexOf("https://") === 0) return false
    // Require at least 3 words so we skip single tokens, flags, and passwords
    var spaces = s.match(/\s+/g)
    if (!spaces || spaces.length < 2) return false
    return true
  }

  function toggleAutoWatch() {
    autoWatch = !autoWatch
    if (autoWatch) {
      checkServerHealth()
      autoWatchProc.running = true
      autoDebounceTimer.restart()
    } else {
      autoWatchProc.running = false
      autoDebounceTimer.stop()
      clipboardPeekProc.running = false
    }
  }

  function copyResult() {
    if (resultText === "" || copyProc.running) return
    copyProc.command = ["wl-copy", "--", root.resultText]
    copyProc.running = true
    justCopied = true
    hasSuggestion = false
    copiedResetTimer.restart()
  }

  function clearAll() {
    sourceText = ""
    resultText = ""
    diffTokens = []
    changesCount = 0
    errorText = ""
    justCopied = false
    hasSuggestion = false
  }

  Timer {
    id: copiedResetTimer
    interval: 1600
    repeat: false
    onTriggered: root.justCopied = false
  }

  // Wait 1.5s after clipboard changes before checking
  Timer {
    id: autoDebounceTimer
    interval: 1500
    repeat: false
    onTriggered: {
      if (!root.autoWatch || !root.serverOnline || root.busy || clipboardPeekProc.running) return
      clipboardPeekProc.command = ["wl-paste", "--no-newline"]
      clipboardPeekProc.running = true
    }
  }

  // Event-driven watcher (zero CPU polling while idle)
  Process {
    id: autoWatchProc
    command: ["wl-paste", "--watch", "echo", "changed"]
    stdout: SplitParser {
      onRead: function(_line) {
        if (root.autoWatch) autoDebounceTimer.restart()
      }
    }
    onExited: {
      if (root.autoWatch) autoRestartTimer.restart()
    }
  }

  Timer {
    id: autoRestartTimer
    interval: 3000
    repeat: false
    onTriggered: {
      if (root.autoWatch && !autoWatchProc.running) autoWatchProc.running = true
    }
  }

  Process {
    id: clipboardPeekProc
    stdout: StdioCollector {
      onStreamFinished: {
        var text = String(this.text || "").trim()
        if (!root.looksLikeProse(text)) return
        if (text === root.lastCheckedText || text === root.resultText) return
        root.lastCheckedText = text
        root.runCheck("clipboard", true)
      }
    }
  }

  Process {
    id: healthProc
    stdout: StdioCollector {
      onStreamFinished: {
        try {
          var parsed = JSON.parse(this.text)
          root.serverOnline = Boolean(parsed.online)
        } catch (e) {
          root.serverOnline = false
        }
      }
    }
  }

  Process {
    id: checkProc
    stdout: StdioCollector {
      onStreamFinished: {
        root.busy = false
        try {
          var parsed = JSON.parse(this.text)
          root.serverOnline = Boolean(parsed.online)
          if (parsed.input) {
            root.sourceText = String(parsed.input)
            root.lastCheckedText = root.sourceText.trim()
          }
          if (parsed.ok) {
            var nextOut = String(parsed.output || "")
            root.resultText = nextOut
            root.diffTokens = Array.isArray(parsed.diff) ? parsed.diff : []
            root.changesCount = Number(parsed.changesCount || 0)
            root.errorText = ""
            root.hasSuggestion = (nextOut !== "" && nextOut.trim() !== root.sourceText.trim())
          } else {
            root.resultText = ""
            root.diffTokens = []
            root.changesCount = 0
            root.hasSuggestion = false
            root.errorText = String(parsed.error || "")
          }
        } catch (e) {
          root.errorText = "Failed to parse helper output."
        }
      }
    }
    onExited: {
      root.busy = false
    }
  }

  Process {
    id: copyProc
  }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "󰓆"
    active: root.busy || root.hasSuggestion
    tooltipText: root.hasSuggestion ? strings.t("status.suggestion") : strings.t("tooltip")
    onPressed: function(mouseButton) {
      if (mouseButton === Qt.RightButton) {
        root.open()
        root.runCheck("clipboard", false)
      } else {
        root.toggle()
      }
    }
  }

  PopupCard {
    id: popup
    anchorItem: root
    bar: root.bar
    owner: root
    open: root.popupOpen
    contentWidth: popup.fittedContentWidth(Style.space(360))
    contentHeight: popup.fittedContentHeight(column.implicitHeight)

    Column {
      id: column
      width: parent.width
      spacing: Style.space(10)

      // Header row
      RowLayout {
        width: parent.width
        spacing: Style.space(8)

        Text {
          textFormat: Text.PlainText
          text: strings.t("title")
          color: Commons.Color.popups.text
          font.family: Style.font.family
          font.pixelSize: Style.font.subtitle
          font.bold: true
          Layout.fillWidth: true
        }

        Rectangle {
          width: Style.space(8)
          height: Style.space(8)
          radius: Style.space(4)
          color: root.busy
            ? Commons.Color.popups.accent
            : (root.serverOnline ? "#4ade80" : "#f87171")
        }

        Text {
          textFormat: Text.PlainText
          text: root.busy
            ? strings.t("status.checking")
            : (root.serverOnline ? strings.t("status.online") : strings.t("status.offline"))
          color: Commons.Color.popups.text
          opacity: 0.72
          font.family: Style.font.family
          font.pixelSize: Style.font.caption
        }
      }

      // Mode pills
      Row {
        width: parent.width
        spacing: Style.space(6)

        Repeater {
          model: [
            { id: "fix", label: "mode.fix" },
            { id: "concise", label: "mode.concise" },
            { id: "polish", label: "mode.polish" },
            { id: "professional", label: "mode.professional" }
          ]

          Rectangle {
            readonly property bool selected: root.activeMode === modelData.id
            height: Style.space(26)
            width: modeLabel.implicitWidth + Style.space(18)
            radius: Style.space(13)
            color: selected
              ? Commons.Color.popups.accent
              : Qt.rgba(1, 1, 1, 0.08)

            Text {
              id: modeLabel
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: strings.t(modelData.label)
              color: selected ? "#0b101b" : Commons.Color.popups.text
              font.family: Style.font.family
              font.pixelSize: Style.font.caption
              font.bold: selected
            }

            MouseArea {
              anchors.fill: parent
              cursorShape: Qt.PointingHandCursor
              onClicked: {
                root.activeMode = modelData.id
                if (root.sourceText !== "" && root.serverOnline) {
                  root.runCheck("clipboard", false)
                }
              }
            }
          }
        }
      }

      // Action buttons
      Flow {
        width: parent.width
        spacing: Style.space(6)

        Rectangle {
          height: Style.space(30)
          width: checkLabel.implicitWidth + Style.space(20)
          radius: Style.space(8)
          color: Commons.Color.popups.accent
          opacity: root.busy ? 0.55 : 1.0

          Text {
            id: checkLabel
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: strings.t("action.check")
            color: "#0b101b"
            font.family: Style.font.family
            font.pixelSize: Style.font.caption
            font.bold: true
          }

          MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: root.runCheck("clipboard", false)
          }
        }

        Rectangle {
          height: Style.space(30)
          width: selLabel.implicitWidth + Style.space(16)
          radius: Style.space(8)
          color: Qt.rgba(1, 1, 1, 0.09)
          opacity: root.busy ? 0.55 : 1.0

          Text {
            id: selLabel
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: strings.t("action.checkSelection")
            color: Commons.Color.popups.text
            font.family: Style.font.family
            font.pixelSize: Style.font.caption
          }

          MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: root.runCheck("selection", false)
          }
        }

        Rectangle {
          height: Style.space(30)
          width: autoLabel.implicitWidth + Style.space(16)
          radius: Style.space(8)
          color: root.autoWatch ? Qt.rgba(0.29, 0.87, 0.50, 0.22) : Qt.rgba(1, 1, 1, 0.07)
          border.width: root.autoWatch ? 1 : 0
          border.color: Qt.rgba(0.29, 0.87, 0.50, 0.55)

          Text {
            id: autoLabel
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: root.autoWatch ? strings.t("action.autoOn") : strings.t("action.autoOff")
            color: root.autoWatch ? "#86efac" : Commons.Color.popups.text
            font.family: Style.font.family
            font.pixelSize: Style.font.caption
            font.bold: root.autoWatch
          }

          MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: root.toggleAutoWatch()
          }
        }

        Rectangle {
          visible: root.resultText !== ""
          height: Style.space(30)
          width: copyLabel.implicitWidth + Style.space(16)
          radius: Style.space(8)
          color: root.justCopied ? "#22c55e" : Qt.rgba(1, 1, 1, 0.14)

          Text {
            id: copyLabel
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: root.justCopied ? strings.t("action.copied") : strings.t("action.copy")
            color: root.justCopied ? "#07140d" : Commons.Color.popups.text
            font.family: Style.font.family
            font.pixelSize: Style.font.caption
            font.bold: root.justCopied
          }

          MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: root.copyResult()
          }
        }
      }

      // Error message
      Text {
        visible: root.errorText !== ""
        width: parent.width
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        text: root.errorText
        color: "#fca5a5"
        font.family: Style.font.family
        font.pixelSize: Style.font.caption
      }

      // Word-level inline diff
      Rectangle {
        visible: root.diffTokens.length > 0 && root.hasSuggestion
        width: parent.width
        height: diffCardCol.implicitHeight + Style.space(14)
        radius: Style.space(8)
        color: Qt.rgba(1, 1, 1, 0.05)
        border.width: 1
        border.color: Qt.rgba(148 / 255, 163 / 255, 184 / 255, 0.22)

        Column {
          id: diffCardCol
          anchors.fill: parent
          anchors.margins: Style.space(7)
          spacing: Style.space(5)

          RowLayout {
            width: parent.width

            Text {
              textFormat: Text.PlainText
              text: strings.t("label.diff")
              color: Commons.Color.popups.text
              opacity: 0.65
              font.family: Style.font.family
              font.pixelSize: Style.font.caption
              font.bold: true
              Layout.fillWidth: true
            }

            Text {
              textFormat: Text.PlainText
              text: root.changesCount === 1 ? "1 change" : (String(root.changesCount) + " changes")
              color: "#7dd3fc"
              font.family: Style.font.family
              font.pixelSize: Style.font.caption
            }
          }

          Flow {
            width: parent.width
            spacing: Style.space(3)

            Repeater {
              model: root.diffTokens

              Rectangle {
                readonly property string op: String(modelData.op || "equal")
                readonly property bool isDel: op === "del"
                readonly property bool isIns: op === "ins"

                height: wTok.implicitHeight + Style.space(3)
                width: wTok.implicitWidth + ((isDel || isIns) ? Style.space(6) : 0)
                radius: Style.space(3)
                color: isDel
                  ? Qt.rgba(248 / 255, 113 / 255, 113 / 255, 0.18)
                  : (isIns ? Qt.rgba(74 / 255, 222 / 255, 128 / 255, 0.20) : "transparent")

                Text {
                  id: wTok
                  anchors.centerIn: parent
                  textFormat: Text.PlainText
                  text: String(modelData.text || "")
                  color: isDel ? "#fca5a5" : (isIns ? "#86efac" : Commons.Color.popups.text)
                  font.family: Style.font.family
                  font.pixelSize: Style.font.body
                  font.bold: isIns
                  font.strikeout: isDel
                }
              }
            }
          }
        }
      }

      // Original preview (fallback when no diff tokens)
      Rectangle {
        visible: root.sourceText !== "" && !(root.diffTokens.length > 0 && root.hasSuggestion)
        width: parent.width
        height: origCol.implicitHeight + Style.space(14)
        radius: Style.space(8)
        color: Qt.rgba(1, 1, 1, 0.05)

        Column {
          id: origCol
          anchors.fill: parent
          anchors.margins: Style.space(7)
          spacing: Style.space(3)

          Text {
            textFormat: Text.PlainText
            text: strings.t("label.original")
            color: Commons.Color.popups.text
            opacity: 0.55
            font.family: Style.font.family
            font.pixelSize: Style.font.caption
          }

          Text {
            width: parent.width
            wrapMode: Text.Wrap
            maximumLineCount: 4
            elide: Text.ElideRight
            textFormat: Text.PlainText
            text: root.sourceText
            color: Commons.Color.popups.text
            opacity: 0.85
            font.family: Style.font.family
            font.pixelSize: Style.font.body
          }
        }
      }

      // Suggested result
      Rectangle {
        visible: root.resultText !== ""
        width: parent.width
        height: resCol.implicitHeight + Style.space(14)
        radius: Style.space(8)
        color: Qt.rgba(0.29, 0.87, 0.50, 0.10)
        border.width: 1
        border.color: Qt.rgba(0.29, 0.87, 0.50, 0.35)

        Column {
          id: resCol
          anchors.fill: parent
          anchors.margins: Style.space(7)
          spacing: Style.space(3)

          RowLayout {
            width: parent.width

            Text {
              textFormat: Text.PlainText
              text: strings.t("label.suggested")
              color: "#86efac"
              font.family: Style.font.family
              font.pixelSize: Style.font.caption
              font.bold: true
              Layout.fillWidth: true
            }

            Text {
              textFormat: Text.PlainText
              text: strings.t("action.clear")
              color: Commons.Color.popups.text
              opacity: 0.55
              font.family: Style.font.family
              font.pixelSize: Style.font.caption

              MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: root.clearAll()
              }
            }
          }

          Text {
            width: parent.width
            wrapMode: Text.Wrap
            maximumLineCount: 8
            elide: Text.ElideRight
            textFormat: Text.PlainText
            text: root.resultText
            color: Commons.Color.popups.text
            font.family: Style.font.family
            font.pixelSize: Style.font.body
          }
        }
      }

      // Empty/offline helper hint
      Text {
        visible: root.sourceText === "" && root.resultText === ""
        width: parent.width
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        text: root.serverOnline ? strings.t("empty.hint") : strings.t("offline.hint")
        color: Commons.Color.popups.text
        opacity: 0.62
        font.family: Style.font.family
        font.pixelSize: Style.font.caption
      }
    }
  }
}
