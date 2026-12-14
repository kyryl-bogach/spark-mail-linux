import QtQuick
import QtQuick.Controls as Controls
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui

Panel {
  id: root
  moduleName: "local.spark-mail"
  manageIpc: false
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight
  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }
  readonly property var locale: Qt.locale(Commons.I18n.formatLocale)
  readonly property color ink: Commons.Color.popups.text
  readonly property color muted: Util.alpha(ink, 0.72)
  readonly property color accent: Commons.Color.accent
  property string helper: decodeURIComponent(Qt.resolvedUrl("helper.py").toString().replace(/^file:\/\//, ""))
  property var emails: []
  property var doneQueue: []
  readonly property var visibleMail: emails.filter(row => !doneQueue.includes(row.id))
  property var events: []
  property string status: "loading"
  property string eventsStatus: "loading"
  property string actionError: ""
  readonly property bool mailBusy: doneQueue.length > 0 || fetch.running || launch.running
  readonly property bool canMarkDone: !calendarView && status === "ok" && !fetch.running && (!launch.running || doneQueue.length > 0)
  property bool updateAvailable: false
  property double nextUpdateCheck: 0
  property bool hasPendingMail: false
  property bool calendarView: false
  property bool unread: false
  property bool more: false
  property int page: 1
  property int cursor: -1
  property double clockMs: Date.now()
  readonly property int staleLimitMs: 5 * 60000
  property double mailUpdated: 0
  property double calendarUpdated: 0
  readonly property double lastUpdate: calendarView ? calendarUpdated : mailUpdated
  readonly property int age: Math.max(0, Math.floor((clockMs - lastUpdate) / 60000))
  readonly property var upcoming: {
    for (const event of events)
      if (event.start_ms !== null && event.start_ms >= clockMs && event.start_ms <= clockMs + 900000)
        return event
    return null
  }
  readonly property bool meetingSoon: upcoming !== null
  readonly property string minutes: meetingSoon ? Commons.I18n.formatNumber(Math.ceil((upcoming.start_ms - clockMs) / 60000)) : ""
  readonly property string iconTooltip: {
    const title = hasPendingMail ? strings.t("pending") : status === "ok" || status === "emptyMail" ? strings.t("idle") : strings.t(status)
    return meetingSoon ? strings.t("meetingTip").arg(title).arg(minutes) : title
  }
  readonly property string currentStatus: calendarView ? eventsStatus : doneQueue.length && !visibleMail.length ? "emptyMail" : status
  readonly property var rows: calendarView ? events : visibleMail
  readonly property bool stale: currentStatus === "timeout" && rows.length > 0
  readonly property bool paging: !calendarView && (page > 1 || more)

  function dayLabel(day, mail) {
    const now = new Date(clockMs)
    if (day.toDateString() === now.toDateString())
      return mail ? timeLabel(day) : strings.t("today")
    now.setDate(now.getDate() + (mail ? -1 : 1))
    if (day.toDateString() === now.toDateString())
      return strings.t(mail ? "yesterday" : "tomorrow")
    return day.toLocaleDateString(locale, mail ? "d MMM" : "ddd, d MMM")
  }
  function timeLabel(day) { return day.toLocaleTimeString(locale, Locale.ShortFormat) }
  function eventTime(event) {
    if (event.start_ms === null) return strings.t("allDay")
    return timeLabel(new Date(event.start_ms)) + " – " + timeLabel(new Date(event.end_ms))
  }
  function eventDetails(event) {
    if (!event.meeting_url) return event.location
    return event.provider + " ↗" + (event.location ? " · " + event.location : "")
  }
  function refresh(mailOnly) {
    if (doneQueue.length || fetch.running || launch.running) return
    actionError = ""
    if (!opened && !mailOnly && (page !== 1 || unread)) resetMail(1, false)
    fetch.command = ["python3", helper, mailOnly ? "mail" : "list", String(page), unread ? "unread" : "all"]
    fetch.running = true
  }
  function accept(result) {
    const oldSelection = rows[cursor]
    status = result.status
    if (status === "updating") {
      updateAvailable = false
      nextUpdateCheck = 0
    }
    if (status !== "timeout") {
      emails = result.emails
      more = !!result.has_more
      mailUpdated = (status === "ok" || status === "emptyMail") ? Date.now() : 0
      if (!mailUpdated || (!unread && page === 1) || emails.length) hasPendingMail = emails.length > 0
    }
    if (result.events_status) {
      eventsStatus = result.events_status
      if (eventsStatus !== "timeout") {
        events = result.events
        calendarUpdated = (eventsStatus === "ok" || eventsStatus === "emptyCalendar") ? Date.now() : 0
      }
    }
    tick()
    if (oldSelection && (!rows[cursor] || oldSelection.id !== rows[cursor].id ||
        oldSelection.start_ms !== rows[cursor].start_ms || oldSelection.meeting_url !== rows[cursor].meeting_url))
      cursor = -1
  }
  function resetMail(number, filtered) {
    page = number
    unread = filtered
    mailUpdated = 0
    emails = []
    more = false
    status = "loading"
    cursor = -1
    flick.contentY = 0
  }
  function loadPage(number, filtered) {
    if (mailBusy || calendarView) return
    resetMail(number, filtered)
    refresh(true)
  }
  function setView(showCalendar) {
    calendarView = showCalendar
    cursor = -1
    flick.contentY = 0
  }
  function tick() {
    clockMs = Date.now()
    if (status === "timeout" && clockMs - mailUpdated > staleLimitMs) {
      emails = []
      more = false
      mailUpdated = 0
      hasPendingMail = false
    }
    if (eventsStatus === "timeout" && clockMs - calendarUpdated > staleLimitMs) {
      events = []
      calendarUpdated = 0
    }
  }
  function open() {
    controller.show()
    setView(false)
    tick()
    if (clockMs - Math.min(mailUpdated, calendarUpdated) > 15000 || status === "timeout" || eventsStatus === "timeout")
      refresh(false)
  }
  function move(dx, dy) {
    if (dx) { setView(dx > 0); return }
    if (!rows.length) return
    cursor = Math.max(0, Math.min(rows.length - 1, cursor + dy))
    const row = entries.itemAt(cursor)
    if (!row) return
    if (row.y < flick.contentY) flick.contentY = row.y
    if (row.y + row.height > flick.contentY + flick.height)
      flick.contentY = row.y + row.height - flick.height
  }
  function run(action, id) {
    if (launch.running || doneQueue.length) return
    if (action === "update") {
      updateAvailable = false
      nextUpdateCheck = 0
    }
    launch.command = ["python3", helper, action].concat(id ? [id] : [])
    launch.running = true
    close()
  }
  function activate(index) {
    if (index < 0 || !rows[index]) run("open")
    else if (calendarView) openEvent(rows[index], false)
    else run("open-email", rows[index].id)
  }
  function openEvent(event, reminder) {
    if (!event) return
    const url = event.meeting_url
    if (!url) {
      if (reminder) setView(true)
      else run("open-calendar")
      return
    }
    if (/^https:\/\//i.test(url) && Qt.openUrlExternally(url)) {
      actionError = ""
      close()
    } else {
      actionError = "meetingError"
    }
  }
  function markDone(index) {
    if (!canMarkDone || !visibleMail[index]?.snapshot) return
    const id = visibleMail[index].id
    cursor = -1
    if (!doneQueue.length) actionError = ""
    doneQueue = doneQueue.concat(id)
    if (!visibleMail.length && !unread && page === 1 && !more) hasPendingMail = false
    if (doneQueue.length === 1) startDone()
  }
  function startDone() {
    const row = emails.find(item => item.id === doneQueue[0])
    launch.command = ["python3", helper, "done", row.id, row.snapshot]
    launch.running = true
  }
  function finishDone(code) {
    const id = doneQueue[0]
    if (code === 0) {
      emails = emails.filter(row => row.id !== id)
    } else {
      if (!calendarView) cursor = -1
      hasPendingMail = true
      actionError = code === 3 ? "doneNotReady" : code === 4 ? "doneChanged" : "doneError"
    }
    doneQueue = doneQueue.slice(1)
    if (doneQueue.length) {
      Qt.callLater(startDone)
      return
    }
    if (!emails.length) status = "emptyMail"
    const error = actionError
    refresh(true)
    actionError = error
  }
  onOpenedChanged: {
    if (opened && Date.now() >= nextUpdateCheck && !releaseCheck.running) {
      updateAvailable = false
      releaseCheck.running = true
    }
  }
  Process {
    id: releaseCheck
    command: ["python3", root.helper, "check-update"]
    stdout: StdioCollector {
      onStreamFinished: {
        const result = text.trim()
        root.updateAvailable = result === "true" && root.status !== "updating"
        root.nextUpdateCheck = Date.now() + (result === "false" ? 6 * 3600000 : 5 * 60000)
      }
    }
  }
  Process {
    id: launch
    onExited: function(code) {
      if (command[2] === "done") {
        root.finishDone(code)
        return
      }
      if (code === 0) return
      root.actionError = ({"open": "openError", "open-email": "threadError", "open-calendar": "calendarError", "update": "updateError"})[command[2]]
      root.controller.show()
    }
  }
  Process {
    id: fetch
    stdout: StdioCollector {
      onStreamFinished: {
        try {
          const result = JSON.parse(text)
          if (!Array.isArray(result.emails) || (result.events_status && !Array.isArray(result.events))) throw Error()
          root.accept(result)
        } catch (error) {
          root.accept({emails: [], events: [], status: "invalidMail", events_status: "invalidCalendar"})
        }
      }
    }
  }
  Timer { interval: 60000; running: true; repeat: true; triggeredOnStart: true; onTriggered: root.refresh(false) }
  Timer { interval: 15000; running: root.opened || root.events.length > 0 || root.status === "timeout"; repeat: true; onTriggered: root.tick() }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "󰇮"
    active: root.hasPendingMail
    activeColor: root.accent
    tooltipText: root.iconTooltip
    onPressed: function(b) {
      if (b === Qt.MiddleButton) root.run("open")
      else root.toggle()
    }
    Rectangle {
      visible: root.meetingSoon
      anchors.right: parent.right
      anchors.top: parent.top
      anchors.rightMargin: Style.space(1)
      anchors.topMargin: Style.space(1)
      width: Style.space(11)
      height: width
      radius: width / 2
      color: Commons.Color.bar.background
      Text {
        anchors.centerIn: parent
        text: "󰃭"
        textFormat: Text.PlainText
        color: Commons.Color.urgent
        font.family: Style.font.family
        font.pixelSize: Style.font.iconSmall
      }
    }
  }

  component Label: Text {
    textFormat: Text.PlainText
    color: root.ink
    font.pixelSize: Style.font.body
    elide: Text.ElideRight
    maximumLineCount: 1
  }
  component Action: Button {
    foreground: root.accent
    fontFamily: headerTitle.font.family
    fontSize: Style.font.bodySmall
    iconSize: Style.font.bodySmall
    horizontalPadding: Style.space(7)
    verticalPadding: Style.space(5)
  }
  component Line: Rectangle {
    width: parent.width
    height: Style.spacing.hairline
    color: Util.alpha(root.ink, 0.14)
  }

  KeyboardPanel {
    id: popup
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keys
    contentWidth: popup.fittedContentWidth(Style.space(496))
    contentHeight: popup.fittedContentHeight(top.height + content.implicitHeight + 2 * flick.gap + footer.height, popup.screenH * 0.8)

    PanelKeyCatcher {
      id: keys
      anchors.fill: parent
      onCloseRequested: root.close()
      onMoveRequested: function(dx, dy) { root.move(dx, dy) }
      onActivateRequested: root.activate(root.cursor)
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(t, modifiers) {
        if (t === "e" && !modifiers) root.markDone(root.cursor)
        if (t === "r") root.refresh(false)
        if (t === "u" && !root.calendarView) root.loadPage(1, !root.unread)
        if (!root.calendarView && t === "]" && root.more) root.loadPage(root.page + 1, root.unread)
        if (!root.calendarView && t === "[" && root.page > 1) root.loadPage(root.page - 1, root.unread)
      }
      Column {
        id: top
        width: parent.width
        Item {
          width: parent.width
          height: Style.space(48)
          Label {
            id: logo
            anchors.verticalCenter: titleRow.verticalCenter
            text: "󰇮"
            font.family: Style.font.family
            font.pixelSize: Style.font.heading
            color: root.accent
          }
          Label {
            id: headerTitle
            anchors.left: logo.right
            anchors.leftMargin: Style.space(9)
            anchors.verticalCenter: titleRow.verticalCenter
            text: "Spark"
            font.pixelSize: Style.font.heading
            font.weight: Font.DemiBold
          }
          Row {
            id: titleRow
            anchors.right: parent.right
            spacing: Style.space(6)
            Action {
              id: updateAction
              visible: root.updateAvailable
              anchors.verticalCenter: parent.verticalCenter
              iconText: "󰇚"
              text: top.width > Style.space(395) ? strings.t("update") : ""
              foreground: root.muted
              tooltipText: strings.t("updateTip")
              enabled: !launch.running && !root.doneQueue.length
              onClicked: root.run("update")
            }
            Action {
              text: strings.t("open")
              bordered: true
              enabled: !launch.running && !root.doneQueue.length
              onClicked: root.run("open")
            }
          }
        }
        Item {
          width: parent.width
          height: Style.space(38)
          Row {
            id: tabs
            spacing: Style.space(10)
            Repeater {
              model: ["mail", "calendar"]
              Action {
                required property string modelData
                readonly property bool current: root.calendarView === (modelData === "calendar")
                text: strings.t(modelData)
                foreground: current ? root.accent : root.muted
                onClicked: root.setView(modelData === "calendar")
                Rectangle {
                  anchors.top: parent.bottom
                  width: parent.width
                  height: Style.space(2)
                  color: root.accent
                  visible: parent.current
                }
              }
            }
          }
          Action {
            anchors.right: parent.right
            visible: !root.calendarView && root.status !== "closed"
            enabled: !root.mailBusy
            foreground: root.unread ? root.accent : root.muted
            selected: root.unread
            iconText: "󰈲"
            text: top.width > Style.space(330) ? strings.t("unread") : ""
            tooltipText: strings.t("unread")
            onClicked: root.loadPage(1, !root.unread)
          }
        }
        Label {
          width: parent.width
          visible: !!root.actionError || root.stale
          text: strings.t(root.actionError || "stale")
          color: Commons.Color.warning
          font.pixelSize: Style.font.bodySmall
          topPadding: Style.space(8)
          bottomPadding: Style.space(4)
          wrapMode: Text.Wrap
          maximumLineCount: 3
        }
      }
      Flickable {
        id: flick
        anchors.left: parent.left
        anchors.right: parent.right
        readonly property int gap: Style.space(12)
        anchors.topMargin: gap
        anchors.bottomMargin: gap
        anchors.top: top.bottom
        anchors.bottom: footer.top
        contentWidth: width
        contentHeight: content.implicitHeight
        interactive: contentHeight > height
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        Controls.ScrollBar.vertical: Controls.ScrollBar {
          visible: flick.interactive
          width: Style.space(4)
          contentItem: Rectangle { color: Util.alpha(root.ink, 0.32) }
          background: Item {}
        }
        Column {
          id: content
          width: flick.width - (flick.interactive ? Style.space(10) : 0)
          Item {
            visible: !root.calendarView && root.meetingSoon && root.eventsStatus === "ok"
            width: parent.width
            height: Style.space(76)
            Rectangle {
              anchors.fill: parent
              anchors.topMargin: Style.space(10)
              anchors.bottomMargin: Style.space(5)
              color: Util.alpha(Commons.Color.warning, meetingMouse.containsMouse ? 0.15 : 0.07)
              Rectangle { width: Style.space(3); height: parent.height; color: Commons.Color.warning }
              Label {
                id: meetingIcon
                anchors.left: parent.left
                anchors.leftMargin: Style.space(14)
                anchors.verticalCenter: parent.verticalCenter
                text: "󰃭"
                font.family: Style.font.family
                font.pixelSize: Style.font.icon
                color: Commons.Color.warning
              }
              Column {
                anchors.left: meetingIcon.right
                anchors.leftMargin: Style.space(12)
                anchors.right: countdown.left
                anchors.rightMargin: Style.space(8)
                anchors.verticalCenter: parent.verticalCenter
                spacing: Style.space(3)
                Label {
                  width: parent.width
                  font.weight: Font.DemiBold
                  text: root.upcoming ? root.upcoming.title || strings.t("untitled") : ""
                }
                Label {
                  width: parent.width
                  color: root.muted
                  font.pixelSize: Style.font.bodySmall
                  text: {
                    if (!root.upcoming) return ""
                    const details = root.eventDetails(root.upcoming)
                    return root.eventTime(root.upcoming) + (details ? " · " + details : "")
                  }
                }
              }
              Label {
                id: countdown
                anchors.right: parent.right
                anchors.rightMargin: Style.space(12)
                anchors.verticalCenter: parent.verticalCenter
                color: Commons.Color.warning
                text: strings.t("soon").arg(root.minutes)
                font.pixelSize: Style.font.bodySmall
                font.weight: Font.DemiBold
              }
              MouseArea {
                id: meetingMouse
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: root.openEvent(root.upcoming, true)
              }
              PanelToolTip { visible: meetingMouse.containsMouse; text: strings.t(root.upcoming?.meeting_url ? "openMeeting" : "showCalendar") }
            }
          }
          Label {
            width: parent.width
            visible: !root.rows.length
            text: strings.t(root.currentStatus === "emptyMail" && root.page > 1 ? "emptyPage" :
                            root.currentStatus === "emptyMail" && root.unread ? "emptyUnread" : root.currentStatus)
            horizontalAlignment: Text.AlignHCenter
            color: root.muted
            wrapMode: Text.Wrap
            maximumLineCount: 4
            padding: Style.space(24)
          }
          Repeater {
            id: entries
            model: root.rows
            Column {
              id: entry
              required property int index
              required property var modelData
              readonly property bool event: modelData.day !== undefined
              readonly property bool soon: event && root.meetingSoon && modelData.start_ms === root.upcoming.start_ms
              readonly property bool linked: event && !!modelData.meeting_url
              width: content.width
              Label {
                width: parent.width
                visible: entry.event && (!entry.index || root.events[entry.index - 1]?.day !== entry.modelData.day)
                text: entry.event ? root.dayLabel(new Date(entry.modelData.day + "T12:00:00"), false) : ""
                topPadding: Style.space(12)
                bottomPadding: Style.space(3)
                color: root.accent
                font.weight: Font.DemiBold
                font.pixelSize: Style.font.bodySmall
              }
              Rectangle {
                width: parent.width
                height: Math.max(Style.space(68), labels.implicitHeight + Style.space(24))
                HoverHandler { id: rowHover }
                color: hover.pressed ? Style.pressedFillFor(root.ink, root.accent)
                     : rowHover.hovered || root.cursor === entry.index ? Style.hoverFillFor(root.ink, root.accent)
                     : "transparent"
                Rectangle {
                  anchors.centerIn: doneButton
                  visible: !entry.event && !doneButton.visible && !!entry.modelData.unread
                  width: Style.space(7)
                  height: width
                  radius: width / 2
                  color: root.accent
                }
                Label {
                  id: times
                  visible: entry.event
                  anchors.left: parent.left
                  anchors.leftMargin: Style.space(5)
                  anchors.verticalCenter: parent.verticalCenter
                  width: Style.space(72)
                  maximumLineCount: 2
                  lineHeight: 1.26
                  font.pixelSize: Style.font.bodySmall
                  color: entry.soon ? Commons.Color.warning : root.muted
                  text: entry.event ? root.eventTime(entry.modelData).replace(" – ", "\n") : ""
                }
                Rectangle {
                  anchors.left: times.right
                  anchors.verticalCenter: parent.verticalCenter
                  visible: entry.event
                  width: Style.space(2)
                  height: parent.height - Style.space(20)
                  color: entry.soon ? Commons.Color.warning : Util.alpha(root.ink, 0.24)
                }
                Column {
                  id: labels
                  anchors.left: parent.left
                  anchors.leftMargin: entry.event ? Style.space(90) : Style.space(39)
                  anchors.right: metadata.left
                  anchors.rightMargin: Style.space(10)
                  anchors.verticalCenter: parent.verticalCenter
                  spacing: Style.space(5)
                  Label {
                    width: parent.width
                    font.weight: entry.event || entry.modelData.unread ? Font.DemiBold : Font.Normal
                    text: entry.event ? entry.modelData.title || strings.t("untitled") :
                          (entry.modelData.sender || strings.t("unknown")) +
                          (entry.modelData.count > 1 ? "  (" + Commons.I18n.formatNumber(entry.modelData.count) + ")" : "")
                  }
                  Label {
                    width: parent.width
                    visible: !!text
                    font.pixelSize: Style.font.bodySmall
                    color: root.muted
                    text: entry.event ? root.eventDetails(entry.modelData) : entry.modelData.subject || strings.t("noSubject")
                  }
                }
                Label {
                  id: metadata
                  anchors.right: parent.right
                  anchors.rightMargin: Style.space(6)
                  anchors.top: labels.top
                  width: Math.min(implicitWidth, parent.width * 0.28)
                  font.pixelSize: Style.font.caption
                  color: entry.soon ? Commons.Color.warning : entry.modelData.unread ? root.accent : root.muted
                  text: entry.event ? (entry.soon ? strings.t("soon").arg(root.minutes) : "") :
                        root.dayLabel(new Date(entry.modelData.date_ms), true)
                }
                Line { anchors.bottom: parent.bottom; visible: entry.index < root.rows.length - 1 }
                MouseArea {
                  id: hover
                  anchors.fill: parent
                  hoverEnabled: true
                  cursorShape: Qt.PointingHandCursor
                  onClicked: root.activate(entry.index)
                }
                MouseArea {
                  id: doneButton
                  visible: !entry.event && !!entry.modelData.snapshot && root.status === "ok" && (rowHover.hovered || root.cursor === entry.index)
                  anchors.left: parent.left
                  anchors.leftMargin: Style.space(3)
                  anchors.verticalCenter: parent.verticalCenter
                  width: Style.space(24)
                  height: width
                  hoverEnabled: true
                  cursorShape: root.canMarkDone ? Qt.PointingHandCursor : Qt.ArrowCursor
                  onClicked: root.markDone(entry.index)
                  opacity: root.canMarkDone ? 1 : 0.4
                  Rectangle {
                    anchors.centerIn: parent
                    width: Style.space(16)
                    height: width
                    radius: width / 2
                    border.color: root.accent
                    border.width: Style.space(1)
                    color: doneButton.containsMouse ? root.accent : "transparent"
                    Label {
                      anchors.centerIn: parent
                      text: "✓"
                      color: doneButton.containsMouse ? Commons.Color.popups.background : root.accent
                      font.pixelSize: Style.space(9)
                      font.weight: Font.Bold
                    }
                  }
                  PanelToolTip { visible: doneButton.containsMouse && root.canMarkDone; text: strings.t("doneTip") }
                }
                PanelToolTip { visible: hover.containsMouse && !doneButton.containsMouse; text: strings.t(entry.linked ? "openMeeting" : entry.event ? "openCalendar" : "openMail") }
              }
            }
          }
        }
      }
      Item {
        id: footer
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        height: Style.space(48)
        readonly property int controlOffset: Style.space(11)
        Label {
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          anchors.verticalCenterOffset: footer.controlOffset
          visible: !root.paging && root.rows.length > 0 && implicitWidth + Style.space(16) < reload.x
          color: root.muted
          text: strings.t("keys")
          font.pixelSize: Style.font.caption
        }
        Row {
          id: pager
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          anchors.verticalCenterOffset: footer.controlOffset
          visible: root.paging
          Action {
            iconText: "‹"
            tooltipText: strings.t("prev")
            enabled: root.page > 1 && !root.mailBusy
            onClicked: root.loadPage(root.page - 1, root.unread)
          }
          Label { anchors.verticalCenter: parent.verticalCenter; text: Commons.I18n.formatNumber(root.page) }
          Action {
            iconText: "›"
            tooltipText: strings.t("next")
            enabled: root.more && !root.mailBusy
            onClicked: root.loadPage(root.page + 1, root.unread)
          }
        }
        Action {
          id: reload
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          anchors.verticalCenterOffset: footer.controlOffset
          foreground: root.muted
          iconText: "󰑐"
          text: root.doneQueue.length ? strings.t("markingDone") + " (" + Commons.I18n.formatNumber(root.doneQueue.length) + ")" : strings.t(
                          fetch.running ? "loading" : root.currentStatus === "timeout" ? "retry" : "refresh")
          tooltipText: !root.lastUpdate ? "" : root.age ? strings.t("age").arg(Commons.I18n.formatNumber(root.age)) : strings.t("fresh")
          enabled: !root.mailBusy
          onClicked: root.refresh(false)
        }
      }
    }
  }
}
