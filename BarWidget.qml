import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

BarWidget {
  id: root
  moduleName: "baraa.claudeusage"
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  // Minutes between reads of the local transcripts.
  property int refreshMinutes: 15

  property bool popupOpen: false
  property string period: "today"
  property string view: "usage"
  property var usage: null
  property bool failed: false
  property string copiedSkill: ""

  readonly property var shown: usage ? usage[period] : null
  readonly property var locale: Qt.locale(Commons.I18n.formatLocale)
  // Folder with your own skills/ and agents/; empty for Claude Code's own.
  readonly property string workflowDir: String(setting("workflowDir", ""))
  readonly property string collector: decodeURIComponent(String(Qt.resolvedUrl("collect.py")).replace(/^file:\/\//, ""))

  function close() { popupOpen = false }
  function refresh() { if (!collectProc.running) collectProc.running = true }

  function tokens(value) {
    var c = Model.compact(value)
    var n = Commons.I18n.formatNumber(c.value, c.decimals)
    return c.unit === "" ? n : strings.t(c.unit).arg(n)
  }

  function percent(value) { return strings.t("percent").arg(Commons.I18n.formatNumber(Math.round(value))) }

  // One value of a tip, as collect.py types them: { tokens | percent | count | text }.
  function tipValue(v) {
    if (v.tokens !== undefined) return root.tokens(v.tokens)
    if (v.text !== undefined) return String(v.text)
    return Commons.I18n.formatNumber(Math.round(v.percent !== undefined ? v.percent : v.count))
  }

  // Filled in one pass, so a "%2" inside a value is never taken for a placeholder.
  function fill(key, values) {
    return strings.t(key).replace(/%([1-9])/g, function(all, n) { return n <= values.length ? values[n - 1] : all })
      // Keeps a command such as /compact on one line.
      .replace(/(^|\s)\/(?=\w)/g, "$1/\u2060")
  }

  function accountName(account) { return account.name ? account.name : strings.t("account").arg(account.short) }

  function nameOf(id) {
    var match = root.usage.accounts.filter(function(a) { return a.id === id })[0]
    return match ? root.accountName(match) : ""
  }


  function openFile(path) {
    root.close()
    Quickshell.execDetached(["omarchy-launch-editor", path])
  }

  // Starts Claude in the workflow's folder, where it adds and changes skills.
  function askClaude(prompt) {
    root.close()
    Quickshell.execDetached({ command: ["omarchy-launch-tui", "claude", prompt], workingDirectory: root.usage.workflow.dir })
  }

  function useIdea(idea) {
    if (idea.kind === "create") { root.askClaude(Model.createPrompt(idea, root.usage.workflow)); return }
    Quickshell.execDetached(["wl-copy", "--", Model.command(idea)])
    root.copiedSkill = idea.skill
    copiedTimer.restart()
  }

  onPopupOpenChanged: if (popupOpen) refresh()

  Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  Process {
    id: collectProc
    command: ["nice", "-n", "19", "python3", "-I", root.collector,
      "--week-start", String(root.locale.firstDayOfWeek % 7), "--lang", Commons.I18n.language || "en",
      "--workflow", root.workflowDir]
    stdout: StdioCollector {
      onStreamFinished: {
        var usage = Model.parse(text)
        root.failed = usage === null
        if (!usage) return
        root.usage = usage
        // The collector reports a new week to one bar only, however many monitors there are.
        if (usage.newReport && usage.report)
          Quickshell.execDetached(["omarchy-notification-send", "-g", "\u{F0E93}", strings.t("notifyTitle"),
            root.fill("notifyBody", [root.tokens(usage.lastWeek.fresh), Commons.I18n.formatNumber(usage.lastWeek.sessions)]),
            "--exec", "omarchy-launch-editor", usage.report])
      }
    }
  }

  Timer {
    interval: root.refreshMinutes * 60000
    running: true
    repeat: true
    triggeredOnStart: true
    onTriggered: root.refresh()
  }

  Timer { id: copiedTimer; interval: 2000; onTriggered: root.copiedSkill = "" }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "\u{F0E93} " + (root.usage ? root.tokens(root.usage.today.fresh) : "–")
    tooltipText: strings.t("tooltip")
    onPressed: function(mouseButton) {
      if (mouseButton === Qt.RightButton) root.refresh()
      else root.popupOpen = !root.popupOpen
    }
  }

  component Label: Text {
    textFormat: Text.PlainText
    color: Commons.Color.popups.text
    font.family: Style.font.family
    font.pixelSize: Style.font.body
  }

  component Heading: Label {
    font.bold: true
    topPadding: Style.space(6)
  }

  component Note: Label {
    width: parent ? parent.width : 0
    wrapMode: Text.Wrap
    opacity: 0.8
  }

  // A label on the start side and its value on the end side.
  component StatRow: Item {
    id: stat
    property string label: ""
    property string detail: ""
    property string value: ""
    property bool marked: false
    width: parent ? parent.width : 0
    implicitHeight: labelText.implicitHeight

    Label {
      id: labelText
      anchors.left: parent.left
      width: Math.min(implicitWidth, detailText.visible ? stat.width * 0.62 : stat.width - valueText.width - Style.space(8))
      text: stat.label
      font.bold: stat.marked
      elide: Text.ElideRight
    }
    Label {
      id: detailText
      visible: stat.detail !== ""
      anchors.left: labelText.right
      anchors.leftMargin: Style.space(6)
      anchors.right: valueText.left
      anchors.rightMargin: Style.space(8)
      anchors.baseline: labelText.baseline
      text: stat.detail
      font.pixelSize: Style.font.caption
      elide: Text.ElideRight
      opacity: 0.6
    }
    Label {
      id: valueText
      anchors.right: parent.right
      text: stat.value
      opacity: 0.8
    }
  }

  // One of your skills or agents: its name, what it is for and its recent uses.
  component FlowRow: Item {
    id: flow
    required property var modelData
    width: parent ? parent.width : 0
    implicitHeight: flowStat.implicitHeight

    Rectangle {
      anchors.fill: parent
      anchors.margins: -Style.space(2)
      radius: Style.space(3)
      color: Commons.Color.popups.text
      opacity: flowMouse.containsMouse ? 0.1 : 0
    }
    StatRow {
      id: flowStat
      label: flow.modelData.name
      detail: flow.modelData.about
      value: flow.modelData.uses > 0 ? Commons.I18n.formatNumber(flow.modelData.uses) : "–"
    }
    MouseArea {
      id: flowMouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: root.openFile(flow.modelData.file)
    }
  }

  PopupCard {
    id: popup
    anchorItem: root
    bar: root.bar
    owner: root
    open: root.popupOpen
    contentWidth: popup.fittedContentWidth(Style.space(420))
    contentHeight: popup.fittedContentHeight(column.implicitHeight)

    Flickable {
      anchors.fill: parent
      contentHeight: column.implicitHeight
      clip: true
      interactive: contentHeight > height
      boundsBehavior: Flickable.StopAtBounds

      Column {
        id: column
        width: parent.width
        spacing: Style.space(6)

        Item {
          width: parent.width
          implicitHeight: views.implicitHeight

          Label {
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            text: strings.t("title")
            font.pixelSize: Style.font.subtitle
            font.bold: true
          }
          ButtonGroup {
            id: views
            anchors.right: parent.right
            focusable: false
            value: root.view
            options: [
              { value: "usage", label: strings.t("usage") },
              { value: "advice", label: strings.t("advice") },
              { value: "workflow", label: strings.t("workflow") }
            ]
            onChanged: function(value) { root.view = value }
          }
        }

        ButtonGroup {
          visible: root.view !== "workflow"
          focusable: false
          value: root.period
          options: [
            { value: "today", label: strings.t("today") },
            { value: "week", label: strings.t("week") },
            { value: "lastWeek", label: strings.t("lastWeek") }
          ]
          onChanged: function(value) { root.period = value }
        }

        Note {
          visible: root.usage === null || root.failed
          text: root.failed ? strings.t("failed") : strings.t("reading")
        }

        Column {
          visible: root.shown !== null && root.view === "usage"
          width: parent.width
          spacing: Style.space(4)

          Label {
            text: root.shown ? strings.t("newTokens").arg(root.tokens(root.shown.fresh)) : ""
            font.pixelSize: Style.font.heading
            font.bold: true
          }
          Note {
            readonly property var change: root.shown ? Model.change(root.shown.fresh, root.shown.before) : null
            visible: change !== null
            text: change ? root.fill(change.key, [Commons.I18n.formatNumber(change.percent)]) : ""
          }
          StatRow { label: strings.t("prompts"); value: root.shown ? Commons.I18n.formatNumber(root.shown.prompts) : "" }
          StatRow { label: strings.t("sessions"); value: root.shown ? Commons.I18n.formatNumber(root.shown.sessions) : "" }
          StatRow { label: strings.t("cached"); value: root.shown ? root.tokens(root.shown.cached) : "" }
          StatRow {
            visible: root.shown !== null && root.shown.models.length > 0
            label: strings.t("models")
            value: root.shown ? root.shown.models.slice(0, 2).map(function(m) {
              return Model.modelName(m.name) + " " + root.percent(100 * m.fresh / Math.max(1, root.shown.fresh))
            }).join("  ") : ""
          }

          // New tokens per day, scaled to the busiest one.
          Row {
            id: chart
            visible: root.shown !== null && root.shown.days.length > 0
            width: parent.width
            height: Style.space(60)
            spacing: Style.space(6)
            readonly property real most: root.shown ? Model.largest(root.shown.days) : 1

            Repeater {
              model: root.shown ? root.shown.days : []
              delegate: Column {
                required property var modelData
                width: (chart.width - chart.spacing * 6) / 7
                height: chart.height
                spacing: Style.space(3)

                Item {
                  width: parent.width
                  height: parent.height - dayName.height - parent.spacing
                  Rectangle {
                    anchors.bottom: parent.bottom
                    width: parent.width
                    height: Math.max(Style.space(2), parent.height * modelData.fresh / chart.most)
                    radius: Style.space(2)
                    color: Commons.Color.accent
                    opacity: modelData.fresh > 0 ? 0.8 : 0.2
                  }
                }
                Label {
                  id: dayName
                  width: parent.width
                  horizontalAlignment: Text.AlignHCenter
                  text: root.locale.dayName(Model.day(modelData.date).getDay(), Locale.NarrowFormat)
                  font.pixelSize: Style.font.caption
                  opacity: 0.6
                }
              }
            }
          }

          Heading { visible: root.usage !== null && root.usage.accounts.length > 0; text: strings.t("accounts") }
          Repeater {
            model: root.usage ? root.usage.accounts : []
            delegate: StatRow {
              required property var modelData
              label: root.accountName(modelData)
              marked: modelData.current
              detail: modelData.session < 0 || modelData.weekly < 0 ? ""
                : root.fill("limits", [root.percent(modelData.session), root.percent(modelData.weekly)])
              value: root.tokens(Model.accountTokens(root.shown, modelData.id))
            }
          }
          Note {
            visible: root.usage !== null && root.usage.switchTo !== ""
            text: visible ? root.fill("switchTo", [root.nameOf(root.usage.switchTo)]) : ""
            color: Commons.Color.urgent
            opacity: 1
          }

          Heading { text: strings.t("tasks") }
          Note { visible: root.shown !== null && root.shown.tasks.length === 0; text: strings.t("empty") }
          Repeater {
            model: root.shown ? root.shown.tasks : []
            delegate: StatRow {
              required property var modelData
              label: modelData.title || strings.t("untitled")
              detail: modelData.project
              value: root.tokens(modelData.fresh)
            }
          }

        }

        Column {
          visible: root.shown !== null && root.view === "advice"
          width: parent.width
          spacing: Style.space(8)

          Heading { text: strings.t("tips") }
          Note { visible: root.shown !== null && root.shown.tips.length === 0; text: strings.t("noTips") }
          Repeater {
            model: root.shown ? root.shown.tips : []
            delegate: Note {
              required property var modelData
              text: root.fill("tip." + modelData.id, modelData.values.map(root.tipValue))
                + (modelData.skill ? " " + root.fill("tipSkill", ["/" + modelData.skill]) : "")
            }
          }

          Heading { visible: root.usage !== null && root.usage.skills.length > 0; text: strings.t("skills") }
          Repeater {
            model: root.usage ? root.usage.skills : []
            delegate: Item {
              id: idea
              required property var modelData
              width: parent ? parent.width : 0
              implicitHeight: Math.max(ideaText.implicitHeight, ideaButton.implicitHeight)

              Note {
                id: ideaText
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                width: parent.width - ideaButton.width - Style.space(10)
                text: root.fill("skill." + idea.modelData.kind, [idea.modelData.text,
                  Commons.I18n.formatNumber(idea.modelData.count), idea.modelData.skill, idea.modelData.plugin])
              }
              Button {
                id: ideaButton
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                bordered: true
                text: idea.modelData.kind === "create" ? strings.t("create")
                  : root.copiedSkill === idea.modelData.skill ? strings.t("copied") : strings.t("copy")
                onClicked: root.useIdea(idea.modelData)
              }
            }
          }

          Row {
            visible: root.usage !== null && root.usage.report !== ""
            topPadding: Style.space(6)
            spacing: Style.space(6)
            Button { text: strings.t("openReport"); bordered: true; onClicked: root.openFile(root.usage.report) }
            Button { text: strings.t("ideas"); bordered: true; onClicked: root.askClaude(Model.ideasPrompt(root.usage.report)) }
          }
        }

        Column {
          id: flowColumn
          visible: root.usage !== null && root.view === "workflow"
          width: parent.width
          spacing: Style.space(4)
          readonly property var mine: root.usage ? root.usage.workflow : ({ skills: [], agents: [] })

          Note { text: strings.t("workflowHint") }
          Heading { text: strings.t("mySkills") }
          Note { visible: flowColumn.mine.skills.length === 0; text: strings.t("noSkills") }
          Repeater { model: Model.inProject(flowColumn.mine.skills, ""); delegate: FlowRow {} }
          Repeater {
            model: Model.projects(flowColumn.mine.skills)
            delegate: Column {
              id: projectSkills
              required property string modelData
              width: parent ? parent.width : 0
              spacing: Style.space(4)
              Heading { text: root.fill("onlyIn", [projectSkills.modelData]) }
              Repeater { model: Model.inProject(flowColumn.mine.skills, projectSkills.modelData); delegate: FlowRow {} }
            }
          }
          Heading { visible: flowColumn.mine.agents.length > 0; text: strings.t("agents") }
          Repeater { model: flowColumn.mine.agents; delegate: FlowRow {} }

          Row {
            topPadding: Style.space(6)
            spacing: Style.space(6)
            Button { text: strings.t("add"); bordered: true; onClicked: root.askClaude(Model.addPrompt(root.usage.workflow)) }
            Button { text: strings.t("improve"); bordered: true; onClicked: root.askClaude(Model.improvePrompt(root.usage.workflow, root.usage.report)) }
          }
        }
      }
    }
  }
}
