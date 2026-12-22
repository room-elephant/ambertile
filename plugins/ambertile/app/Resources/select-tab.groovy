// Runs inside a JetBrains IDE, through its `ideScript` command. Selects the terminal tab
// whose shell is one of PIDS, then writes "selected" or the reason it couldn't to RESULT.
import com.intellij.ide.impl.ProjectUtil
import com.intellij.ide.plugins.PluginManagerCore
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.extensions.PluginId
import com.intellij.openapi.project.Project
import com.intellij.openapi.project.ProjectManager
import com.intellij.openapi.wm.ToolWindowManager
import com.intellij.ui.content.Content

def PIDS = [@PIDS@] as Set
def RESULT = new File('@RESULT@')

def contentsOf = { Project p ->
  ToolWindowManager.getInstance(p).getToolWindow("Terminal")?.contentManagerIfCreated?.contents?.toList() ?: []
}

// A script doesn't see the terminal plugin's classes. The new terminal's are in a module with a
// class loader of its own, which is reached through the tabs on screen.
def loaders = { projects ->
  def found = new LinkedHashSet()
  found << PluginManagerCore.getPlugin(PluginId.getId("org.jetbrains.plugins.terminal"))?.pluginClassLoader
  def walk
  walk = { c ->
    found << c.class.classLoader
    if (c instanceof java.awt.Container) c.components.each { walk(it) }
  }
  projects.each { p -> contentsOf(p).each { walk(it.component) } }
  found.findAll { it != null }
}

def find = { projects ->
  def all = loaders(projects)
  def load = { name ->
    all.findResult { l -> try { Class.forName(name, true, l) } catch (ClassNotFoundException e) { null } }
  }
  def tabs = load("com.intellij.terminal.frontend.toolwindow.TerminalToolWindowTabsManager")
  def classic = load("org.jetbrains.plugins.terminal.TerminalToolWindowManager")
  for (p in projects) {
    for (t in (tabs?.getMethod("getInstance", Project)?.invoke(null, p)?.tabs ?: [])) {
      def options = t.view.startupOptionsDeferred
      if (options.isCompleted() && options.getCompleted().pid in PIDS) return [p, t.content]
    }
    for (c in contentsOf(p)) {
      def connector = classic?.getMethod("findWidgetByContent", Content)?.invoke(null, c)?.ttyConnector
      if (connector?.hasProperty("process") && connector.process.pid() in PIDS) return [p, c]
    }
  }
  null
}

ApplicationManager.application.invokeLater({
  def result
  try {
    def hit = find(ProjectManager.instance.openProjects.toList())
    if (hit) {
      def (project, content) = hit
      content.manager.setSelectedContent(content, true)
      ToolWindowManager.getInstance(project).getToolWindow("Terminal").activate(null, true)
      ProjectUtil.focusProjectWindow(project, true)
      result = "selected"
    } else {
      result = "no terminal tab has this session"
    }
  } catch (Throwable e) {
    result = e.toString()
  }
  RESULT.text = result + "\n"
} as Runnable)
