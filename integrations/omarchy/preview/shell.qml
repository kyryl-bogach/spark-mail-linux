import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons
import "plugin" as Plugin

ShellRoot {
  property int captures: 0
  readonly property string mockHelper: decodeURIComponent(Qt.resolvedUrl("mock_helper.py").toString().replace(/^file:\/\//, ""))

  function capture(item, name) {
    var accepted = item.grabToImage(function(result) {
      if (!result.saveToFile(Quickshell.env("SPARK_PREVIEW_OUT_DIR") + "/" + name)) {
        console.log("CAPTURE_FAILED=" + name)
        Qt.quit()
        return
      }
      captures++
      if (captures === 2) {
        popupWidget.previewKeys.moveRequested(1, 0)
        calendarCheck.start()
      } else if (captures === 3) {
        popupWidget.previewPopup.contentWidth = Style.space(312)
        popupWidget.events = Array(30).fill(popupWidget.events[0])
        scrollCheck.start()
      }
    }, Qt.size(Math.round(item.width * 2), Math.round(item.height * 2)))
    if (!accepted) { console.log("CAPTURE_FAILED=" + name); Qt.quit() }
  }

  PanelWindow {
    visible: true
    anchors.top: true
    anchors.left: true
    anchors.right: true
    screen: Quickshell.screens[0]
    implicitHeight: Style.bar.sizeHorizontal
    exclusionMode: ExclusionMode.Ignore
    color: "transparent"
    Plugin.BarWidget {
      id: popupWidget
      anchors.right: parent.right
      anchors.rightMargin: Style.space(30)
      anchors.verticalCenter: parent.verticalCenter
      helper: mockHelper
    }
  }

  FloatingWindow {
    visible: true
    implicitWidth: Style.space(520)
    implicitHeight: Style.space(160)
    color: Commons.Color.background
    Item {
      anchors.centerIn: parent
      width: Style.space(480)
      height: states.height
      Column {
        id: states
        width: parent.width
        height: Style.space(120)
        Rectangle {
          width: parent.width
          height: parent.height
          color: Commons.Color.bar.background
          Row {
            anchors.centerIn: parent
            spacing: 0
            Item {
              width: states.width / 4; height: Style.space(80)
              Plugin.BarWidget { id: empty; helper: mockHelper; anchors.horizontalCenter: parent.horizontalCenter; y: Style.space(16) }
              Text { anchors.horizontalCenter: parent.horizontalCenter; y: Style.space(56); text: "Empty"; color: Commons.Color.foreground; font.pixelSize: Style.font.bodySmall }
            }
            Item {
              width: states.width / 4; height: Style.space(80)
              Plugin.BarWidget { id: pending; helper: mockHelper; anchors.horizontalCenter: parent.horizontalCenter; y: Style.space(16) }
              Text { anchors.horizontalCenter: parent.horizontalCenter; y: Style.space(56); text: "Pending mail"; color: Commons.Color.foreground; font.pixelSize: Style.font.bodySmall }
            }
            Item {
              width: states.width / 4; height: Style.space(80)
              Plugin.BarWidget { id: meeting; helper: mockHelper; anchors.horizontalCenter: parent.horizontalCenter; y: Style.space(16) }
              Text { anchors.horizontalCenter: parent.horizontalCenter; y: Style.space(56); text: "Meeting soon"; color: Commons.Color.foreground; font.pixelSize: Style.font.bodySmall }
            }
            Item {
              width: states.width / 4; height: Style.space(80)
              Plugin.BarWidget { id: both; helper: mockHelper; anchors.horizontalCenter: parent.horizontalCenter; y: Style.space(16) }
              Text { anchors.horizontalCenter: parent.horizontalCenter; y: Style.space(56); text: "Both"; color: Commons.Color.foreground; font.pixelSize: Style.font.bodySmall }
            }
          }
        }
      }
    }
  }

  Timer {
    id: ready
    interval: 100
    running: true
    repeat: true
    onTriggered: {
      if ([popupWidget, empty, pending, meeting, both].some(function(widget) {
        return widget.status !== "ok" || widget.emails.length !== 5 || widget.events.length !== 3
      })) return
      stop()
      popupWidget.controller.show()
      popupWidget.cursor = 0
      empty.emails = []; empty.hasPendingMail = false; empty.events = []
      pending.events = []
      meeting.emails = []; meeting.hasPendingMail = false
      settle.start()
    }
  }
  Timer {
    id: settle
    interval: 300
    onTriggered: {
      check(popupWidget.nextUpdateCheck > Date.now() && !popupWidget.previewUpdateAction.visible, "current-release")
      popupWidget.updateAvailable = true
      check(popupWidget.previewUpdateAction.visible && popupWidget.previewUpdateAction.enabled, "pending-update")
      popupWidget.updateAvailable = false
      capture(popupWidget.previewPopup.previewCard, "omarchy-plugin.png")
      capture(states, "omarchy-plugin-indicators.png")
    }
  }
  function check(condition, name) {
    if (!condition) {
      console.log("CAPTURE_FAILED=" + name)
      Qt.quit()
    }
  }

  Timer {
    id: calendarCheck
    interval: 400
    onTriggered: {
      check(popupWidget.calendarView && popupWidget.previewEntries.count === 3, "calendar-tab")
      check(popupWidget.previewFlick.height > 0, "calendar-height")
      capture(popupWidget.previewPopup.previewCard, "omarchy-calendar.png")
    }
  }
  Timer {
    id: scrollCheck
    interval: 400
    onTriggered: {
      check(popupWidget.previewFlick.interactive, "scroll")
      check(popupWidget.previewPopup.contentHeight <= popupWidget.previewPopup.screenH * 0.8 + 1, "height")
      for (let n = 0; n < 30; n++) popupWidget.previewKeys.moveRequested(0, 1)
      check(popupWidget.cursor === 29 && popupWidget.previewFlick.contentY > 0, "keyboard-scroll")
      popupWidget.previewKeys.moveRequested(-1, 0)
      check(!popupWidget.calendarView && popupWidget.cursor === -1, "inbox-tab")
      popupWidget.accept({status: "timeout", emails: []})
      check(popupWidget.stale && popupWidget.emails.length === 5, "stale")
      popupWidget.mailUpdated = Date.now() - 301000
      popupWidget.accept({status: "timeout", emails: []})
      check(!popupWidget.emails.length && !popupWidget.hasPendingMail, "expiry")
      popupWidget.accept({status: "noAccounts", emails: [], events_status: "noAccounts", events: []})
      check(!popupWidget.events.length && !popupWidget.meetingSoon, "revoked")
      popupWidget.accept({status: "emptyMail", emails: [], events_status: "emptyCalendar", events: []})
      emptyCheck.start()
    }
  }
  Timer {
    id: emptyCheck
    interval: 400
    onTriggered: {
      check(popupWidget.previewFlick.height > 0 && !popupWidget.previewFlick.interactive, "empty")
      popupWidget.loadPage(1, true)
      filtered.start()
    }
  }
  Timer {
    id: filtered
    interval: 100
    repeat: true
    onTriggered: {
      if (popupWidget.status !== "ok") return
      check(popupWidget.unread && popupWidget.emails.length === 3, "unread-filter")
      stop()
      popupWidget.previewKeys.moveRequested(0, 1)
      popupWidget.previewKeys.textKey("e", 0)
      check(popupWidget.mailBusy && popupWidget.rows.length === 2 && popupWidget.rows[0].id === "2", "optimistic-done")
      popupWidget.markDone(0)
      popupWidget.markDone(0)
      check(popupWidget.doneQueue.join(",") === "1,2,3" && !popupWidget.rows.length, "queued-done")
      check(popupWidget.currentStatus === "emptyMail" && popupWidget.hasPendingMail, "filtered-badge")
      check(popupWidget.opened, "done-keeps-popup-open")
      failureCheck.start()
    }
  }
  Timer {
    id: failureCheck
    interval: 100
    repeat: true
    onTriggered: {
      if (popupWidget.mailBusy) return
      check(popupWidget.actionError === "doneNotReady" && popupWidget.emails.length === 1 && popupWidget.emails[0].id === "2", "done-not-ready")
      stop()
      check(popupWidget.stale && !popupWidget.doneQueue.length, "rollback-on-refresh-timeout")
      check(!popupWidget.previewLink, "no-automatic-meeting")
      popupWidget.openEvent(popupWidget.events[1], true)
      check(popupWidget.calendarView && !popupWidget.previewLink, "room-reminder")
      popupWidget.cursor = 2
      popupWidget.previewKeys.activateRequested(0)
      check(popupWidget.previewLink === "https://meet.example.test/300" && popupWidget.actionError === "meetingError", "failed-link")
      popupWidget.cursor = 0
      popupWidget.previewKeys.activateRequested(0)
      check(popupWidget.previewLink === "https://meet.example.test/8" && !popupWidget.actionError, "calendar-link")
      popupWidget.previewLink = ""
      popupWidget.setView(false)
      popupWidget.openEvent(popupWidget.upcoming, true)
      check(popupWidget.previewLink === "https://meet.example.test/8", "reminder-link")
      Qt.quit()
    }
  }
  Timer { interval: 10000; running: true; onTriggered: { console.log("CAPTURE_FAILED=timeout"); Qt.quit() } }
}
