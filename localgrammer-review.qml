import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import Quickshell.Wayland

PanelWindow {
  id: win

  WlrLayershell.layer: WlrLayer.Overlay
  WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive
  WlrLayershell.namespace: "localgrammer-review"

  anchors {
    top: true
    left: true
  }

  color: "transparent"

  property string origText: ""
  property string fixedText: ""
  property int posX: 400
  property int posY: 300
  property int monW: 1920
  property int monH: 1080
  readonly property int cardWidth: Math.min(460, Math.max(280, monW - 36))
  property bool decided: false

  readonly property int clampedX: Math.max(16, Math.min(posX - Math.round(cardWidth / 2), Math.max(16, monW - cardWidth - 16)))
  readonly property int clampedY: {
    var h = Math.max(150, card.implicitHeight + 16)
    var below = posY + 24
    if (below + h <= monH - 16) return Math.max(38, below)
    return Math.max(38, posY - h - 18)
  }

  margins.left: clampedX
  margins.top: clampedY

  implicitWidth: cardWidth + 16
  implicitHeight: Math.max(120, card.implicitHeight + 16)

  function finish(choice) {
    if (decided) return
    decided = true
    writeProc.command = [
      "python3", "-c",
      "import sys; open('/tmp/localgrammer-decision.txt', 'w').write(sys.argv[1])",
      choice
    ]
    writeProc.running = true
  }

  Process {
    id: loadProc
    command: ["cat", "/tmp/localgrammer-review.json"]
    running: true
    stdout: StdioCollector {
      onStreamFinished: {
        try {
          var data = JSON.parse(this.text)
          win.origText = String(data.orig || "")
          win.fixedText = String(data.fixed || "")
          win.posX = Number(data.x || 500)
          win.posY = Number(data.y || 350)
          win.monW = Number(data.monW || 1920)
          win.monH = Number(data.monH || 1080)
        } catch (e) {
          win.finish("decline")
        }
      }
    }
  }

  Process {
    id: writeProc
    onExited: Qt.quit()
  }

  Item {
    id: keyCatcher
    anchors.fill: parent
    focus: true

    Keys.onPressed: function(event) {
      if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Tab || event.key === Qt.Key_Y) {
        event.accepted = true
        win.finish("accept")
      } else if (event.key === Qt.Key_Escape || event.key === Qt.Key_N || event.key === Qt.Key_Q) {
        event.accepted = true
        win.finish("decline")
      }
    }

    Rectangle {
      id: card
      anchors.centerIn: parent
      width: win.cardWidth
      implicitHeight: contentCol.implicitHeight + 24
      radius: 12
      color: Qt.rgba(16 / 255, 24 / 255, 41 / 255, 0.95)
      border.width: 1
      border.color: Qt.rgba(148 / 255, 197 / 255, 255 / 255, 0.28)

      Column {
        id: contentCol
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 12
        spacing: 8

        // Header
        RowLayout {
          width: parent.width
          spacing: 6

          Text {
            textFormat: Text.PlainText
            text: "󰓆  Inline fix"
            color: "#e2e8f0"
            font.pixelSize: 13
            font.bold: true
            Layout.fillWidth: true
          }

          Text {
            textFormat: Text.PlainText
            text: "Enter accept  •  Esc decline"
            color: "#94a3b8"
            font.pixelSize: 11
          }
        }

        // Original (compact, muted)
        Rectangle {
          width: parent.width
          height: origLabel.implicitHeight + 12
          radius: 8
          color: Qt.rgba(248 / 255, 113 / 255, 113 / 255, 0.08)
          border.width: 1
          border.color: Qt.rgba(248 / 255, 113 / 255, 113 / 255, 0.20)

          Text {
            id: origLabel
            anchors.fill: parent
            anchors.margins: 6
            wrapMode: Text.Wrap
            maximumLineCount: 3
            elide: Text.ElideRight
            textFormat: Text.PlainText
            text: win.origText
            color: "#fca5a5"
            font.pixelSize: 12
            font.strikeout: true
          }
        }

        // Suggested fix (highlighted)
        Rectangle {
          width: parent.width
          height: fixedLabel.implicitHeight + 14
          radius: 8
          color: Qt.rgba(74 / 255, 222 / 255, 128 / 255, 0.12)
          border.width: 1
          border.color: Qt.rgba(74 / 255, 222 / 255, 128 / 255, 0.42)

          Text {
            id: fixedLabel
            anchors.fill: parent
            anchors.margins: 7
            wrapMode: Text.Wrap
            maximumLineCount: 6
            elide: Text.ElideRight
            textFormat: Text.PlainText
            text: win.fixedText
            color: "#ecfdf5"
            font.pixelSize: 13
          }
        }

        // Accept / Decline buttons
        RowLayout {
          width: parent.width
          spacing: 8

          Item { Layout.fillWidth: true }

          Rectangle {
            height: 28
            width: declineTxt.implicitWidth + 22
            radius: 8
            color: declineMouse.containsMouse ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(1, 1, 1, 0.07)
            border.width: 1
            border.color: Qt.rgba(1, 1, 1, 0.14)

            Text {
              id: declineTxt
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: "Decline (Esc)"
              color: "#cbd5e1"
              font.pixelSize: 12
            }

            MouseArea {
              id: declineMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: win.finish("decline")
            }
          }

          Rectangle {
            height: 28
            width: acceptTxt.implicitWidth + 22
            radius: 8
            color: acceptMouse.containsMouse ? "#4ade80" : "#22c55e"

            Text {
              id: acceptTxt
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: "Accept (Enter)"
              color: "#052e16"
              font.pixelSize: 12
              font.bold: true
            }

            MouseArea {
              id: acceptMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: win.finish("accept")
            }
          }
        }
      }
    }
  }
}
