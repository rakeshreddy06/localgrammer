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
  property var hunks: []
  property var hunkStates: ({})   // map changeId -> bool (true = accept new, false = keep orig)
  property int changeTotal: 0
  property int acceptedCount: 0
  property int focusedChangeId: 0
  property int posX: 400
  property int posY: 300
  property int monW: 1920
  property int monH: 1080
  readonly property int cardWidth: Math.min(540, Math.max(300, monW - 36))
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
  implicitHeight: Math.max(130, card.implicitHeight + 16)

  function recomputeAcceptedCount() {
    var n = 0
    for (var i = 0; i < changeTotal; i++) {
      if (hunkStates[String(i)] !== false) n++
    }
    acceptedCount = n
  }

  function isHunkAccepted(cid) {
    return hunkStates[String(cid)] !== false
  }

  function toggleHunk(cid) {
    var next = ({})
    for (var k in hunkStates) next[k] = hunkStates[k]
    next[String(cid)] = !isHunkAccepted(cid)
    hunkStates = next
    focusedChangeId = cid
    recomputeAcceptedCount()
  }

  function setAllHunks(val) {
    var next = ({})
    for (var i = 0; i < changeTotal; i++) next[String(i)] = val
    hunkStates = next
    recomputeAcceptedCount()
  }

  function buildFinalText() {
    if (!hunks || hunks.length === 0) return fixedText
    var parts = []
    var prevWasDeleted = false
    for (var i = 0; i < hunks.length; i++) {
      var h = hunks[i]
      if (h.kind === "space") {
        // Avoid doubled spaces when a deletion hunk is accepted
        if (!prevWasDeleted) parts.push(String(h.text || ""))
        prevWasDeleted = false
      } else if (h.kind === "equal") {
        parts.push(String(h.text || ""))
        prevWasDeleted = false
      } else if (h.kind === "change") {
        var accepted = isHunkAccepted(h.id)
        var piece = accepted ? String(h.new || "") : String(h.orig || "")
        if (piece !== "") {
          parts.push(piece)
          prevWasDeleted = false
        } else {
          prevWasDeleted = true
        }
      }
    }
    return parts.join("").trim()
  }

  function finish(choice) {
    if (decided) return
    decided = true
    var finalText = (choice === "accept") ? buildFinalText() : ""
    if (choice === "accept" && finalText === origText.trim()) {
      choice = "decline"
    }
    var payload = JSON.stringify({ decision: choice, text: finalText })
    writeProc.command = [
      "python3", "-c",
      "import sys; open('/tmp/localgrammer-decision.json', 'w', encoding='utf-8').write(sys.argv[1])",
      payload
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
          var loadedHunks = Array.isArray(data.hunks) ? data.hunks : []
          win.hunks = loadedHunks
          var st = ({})
          var count = 0
          for (var i = 0; i < loadedHunks.length; i++) {
            if (loadedHunks[i].kind === "change") {
              st[String(loadedHunks[i].id)] = loadedHunks[i].accepted !== false
              count++
            }
          }
          win.hunkStates = st
          win.changeTotal = count
          win.focusedChangeId = 0
          win.recomputeAcceptedCount()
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
      if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
        event.accepted = true
        win.finish("accept")
      } else if (event.key === Qt.Key_Escape || event.key === Qt.Key_Q) {
        event.accepted = true
        win.finish("decline")
      } else if ((event.key === Qt.Key_Right || event.key === Qt.Key_Tab || event.key === Qt.Key_L) && win.changeTotal > 0) {
        event.accepted = true
        win.focusedChangeId = (win.focusedChangeId + 1) % win.changeTotal
      } else if ((event.key === Qt.Key_Left || event.key === Qt.Key_Backtab || event.key === Qt.Key_H) && win.changeTotal > 0) {
        event.accepted = true
        win.focusedChangeId = (win.focusedChangeId - 1 + win.changeTotal) % win.changeTotal
      } else if (event.key === Qt.Key_Space && win.changeTotal > 0) {
        event.accepted = true
        win.toggleHunk(win.focusedChangeId)
      } else if (event.key === Qt.Key_A && win.changeTotal > 0) {
        event.accepted = true
        win.setAllHunks(true)
      } else if (event.key === Qt.Key_D && win.changeTotal > 0) {
        event.accepted = true
        win.setAllHunks(false)
      }
    }

    Rectangle {
      id: card
      anchors.centerIn: parent
      width: win.cardWidth
      implicitHeight: contentCol.implicitHeight + 24
      radius: 12
      color: Qt.rgba(16 / 255, 24 / 255, 41 / 255, 0.99)
      border.width: 1
      border.color: Qt.rgba(148 / 255, 197 / 255, 255 / 255, 0.30)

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
            text: "󰓆  localgrammer"
            color: "#e2e8f0"
            font.pixelSize: 13
            font.bold: true
          }

          Rectangle {
            visible: win.changeTotal > 0
            height: 18
            width: countLbl.implicitWidth + 12
            radius: 9
            color: Qt.rgba(56 / 255, 189 / 255, 248 / 255, 0.16)
            border.width: 1
            border.color: Qt.rgba(56 / 255, 189 / 255, 248 / 255, 0.35)

            Text {
              id: countLbl
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: win.acceptedCount + "/" + win.changeTotal + " selected"
              color: "#7dd3fc"
              font.pixelSize: 10
              font.bold: true
            }
          }

          Item { Layout.fillWidth: true }

          Text {
            visible: win.changeTotal > 1
            textFormat: Text.PlainText
            text: "All"
            color: allMouse.containsMouse ? "#86efac" : "#94a3b8"
            font.pixelSize: 11
            font.bold: true
            MouseArea {
              id: allMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: win.setAllHunks(true)
            }
          }

          Text {
            visible: win.changeTotal > 1
            textFormat: Text.PlainText
            text: "•"
            color: "#475569"
            font.pixelSize: 11
          }

          Text {
            visible: win.changeTotal > 1
            textFormat: Text.PlainText
            text: "None"
            color: noneMouse.containsMouse ? "#fca5a5" : "#94a3b8"
            font.pixelSize: 11
            MouseArea {
              id: noneMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: win.setAllHunks(false)
            }
          }
        }

        // Interactive per-hunk inline diff (click or Space to toggle each change!)
        Rectangle {
          visible: win.hunks.length > 0
          width: parent.width
          height: Math.min(180, diffFlow.implicitHeight + 18)
          radius: 8
          color: Qt.rgba(15 / 255, 23 / 255, 42 / 255, 0.90)
          border.width: 1
          border.color: Qt.rgba(148 / 255, 163 / 255, 184 / 255, 0.24)
          clip: true

          Flickable {
            anchors.fill: parent
            anchors.margins: 9
            contentWidth: width
            contentHeight: diffFlow.implicitHeight
            clip: true

            Flow {
              id: diffFlow
              width: parent.width
              spacing: 4

              Repeater {
                model: win.hunks

                Item {
                  readonly property string kind: String(modelData.kind || "equal")
                  readonly property bool isChange: kind === "change"
                  readonly property bool isSpace: kind === "space"
                  readonly property int cid: isChange ? Number(modelData.id) : -1
                  readonly property bool isAccepted: isChange ? (win.hunkStates[String(cid)] !== false) : true
                  readonly property bool isFocused: isChange && win.focusedChangeId === cid

                  visible: !isSpace
                  width: isChange ? hunkBox.width : plainTok.implicitWidth
                  height: isChange ? hunkBox.height : (plainTok.implicitHeight + 6)

                  // Unchanged text
                  Text {
                    id: plainTok
                    visible: !parent.isChange && !parent.isSpace
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
                    text: String(modelData.text || "")
                    color: "#e2e8f0"
                    font.pixelSize: 13
                  }

                  // Clickable change hunk pill (toggles Apply vs Keep Original)
                  Rectangle {
                    id: hunkBox
                    visible: parent.isChange
                    height: hunkRow.implicitHeight + 6
                    width: hunkRow.implicitWidth + 10
                    radius: 6
                    color: parent.isAccepted
                      ? Qt.rgba(74 / 255, 222 / 255, 128 / 255, hunkMouse.containsMouse ? 0.24 : 0.14)
                      : Qt.rgba(148 / 255, 163 / 255, 184 / 255, hunkMouse.containsMouse ? 0.20 : 0.12)
                    border.width: parent.isFocused ? 2 : 1
                    border.color: parent.isFocused
                      ? "#38bdf8"
                      : (parent.isAccepted
                          ? Qt.rgba(74 / 255, 222 / 255, 128 / 255, 0.50)
                          : Qt.rgba(248 / 255, 113 / 255, 113 / 255, 0.45))

                    Row {
                      id: hunkRow
                      anchors.centerIn: parent
                      spacing: 4

                      Text {
                        visible: String(modelData.orig || "") !== ""
                        textFormat: Text.PlainText
                        text: String(modelData.orig || "")
                        color: parent.parent.parent.isAccepted ? "#fca5a5" : "#f8fafc"
                        font.pixelSize: 12
                        font.strikeout: parent.parent.parent.isAccepted
                        font.bold: !parent.parent.parent.isAccepted
                        opacity: parent.parent.parent.isAccepted ? 0.85 : 1.0
                      }

                      Text {
                        visible: String(modelData.orig || "") !== "" && String(modelData.new || "") !== ""
                        textFormat: Text.PlainText
                        text: "→"
                        color: "#64748b"
                        font.pixelSize: 11
                      }

                      Text {
                        visible: String(modelData.new || "") !== ""
                        textFormat: Text.PlainText
                        text: String(modelData.new || "")
                        color: parent.parent.parent.isAccepted ? "#86efac" : "#94a3b8"
                        font.pixelSize: 13
                        font.bold: parent.parent.parent.isAccepted
                        font.strikeout: !parent.parent.parent.isAccepted
                        opacity: parent.parent.parent.isAccepted ? 1.0 : 0.65
                      }

                      Text {
                        textFormat: Text.PlainText
                        text: parent.parent.parent.isAccepted ? "✓" : "✕"
                        color: parent.parent.parent.isAccepted ? "#4ade80" : "#f87171"
                        font.pixelSize: 10
                        font.bold: true
                      }
                    }

                    MouseArea {
                      id: hunkMouse
                      anchors.fill: parent
                      hoverEnabled: true
                      cursorShape: Qt.PointingHandCursor
                      onClicked: win.toggleHunk(parent.parent.cid)
                    }
                  }
                }
              }
            }
          }
        }

        // Live preview of the exact final sentence that will be pasted
        Rectangle {
          visible: win.hunks.length > 0
          width: parent.width
          height: previewText.implicitHeight + 10
          radius: 6
          color: Qt.rgba(255, 255, 255, 0.04)

          Text {
            id: previewText
            anchors.fill: parent
            anchors.margins: 5
            wrapMode: Text.Wrap
            maximumLineCount: 3
            elide: Text.ElideRight
            textFormat: Text.PlainText
            text: "Result: " + win.buildFinalText()
            color: win.acceptedCount === 0 ? "#94a3b8" : "#cbd5e1"
            font.pixelSize: 11
          }
        }

        // Action row
        RowLayout {
          width: parent.width
          spacing: 8

          Text {
            textFormat: Text.PlainText
            text: "Click word / ←→ + Space to toggle"
            color: "#64748b"
            font.pixelSize: 10
          }

          Item { Layout.fillWidth: true }

          Rectangle {
            height: 28
            width: declineTxt.implicitWidth + 20
            radius: 8
            color: declineMouse.containsMouse ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(1, 1, 1, 0.07)
            border.width: 1
            border.color: Qt.rgba(1, 1, 1, 0.14)

            Text {
              id: declineTxt
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: "Cancel (Esc)"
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
            width: acceptTxt.implicitWidth + 20
            radius: 8
            color: win.acceptedCount === 0
              ? Qt.rgba(148 / 255, 163 / 255, 184 / 255, 0.25)
              : (acceptMouse.containsMouse ? "#4ade80" : "#22c55e")

            Text {
              id: acceptTxt
              anchors.centerIn: parent
              textFormat: Text.PlainText
              text: win.acceptedCount === 0
                ? "Keep original"
                : (win.acceptedCount === win.changeTotal
                    ? "Apply all (Enter)"
                    : "Apply " + win.acceptedCount + " (Enter)")
              color: win.acceptedCount === 0 ? "#cbd5e1" : "#052e16"
              font.pixelSize: 12
              font.bold: true
            }

            MouseArea {
              id: acceptMouse
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: win.finish(win.acceptedCount === 0 ? "decline" : "accept")
            }
          }
        }
      }
    }
  }
}
