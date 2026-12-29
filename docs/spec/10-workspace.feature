@workspace
Feature: Projects, navigation and settings

  @WRK-01
  Scenario: Projects
    When I create or switch project
    Then every page saves to and opens from that project's folder
    And the active project is always visible in the footer
    And the project is remembered

  @WRK-02
  Scenario: Folders appear only on save
    When I open pages
    Then no folder is created
    And a missing working folder, such as an unplugged drive, is not recreated by a dialog

  @WRK-03
  Scenario: Switching waits for work
    When a transfer, export, recording or move is still running
    Then switching project is refused and the running work is named

  @WRK-04
  Scenario: Project names
    Then names must be valid Windows folder names of up to 80 characters
    And names that differ only in case are the same project

  @WRK-05
  Scenario: Files from earlier versions
    Given earlier versions left files in the application data folder
    When I choose to move them
    Then they move into the project, nothing is overwritten, and skipped or failed items are listed

  @WRK-06
  Scenario: Pages keep their work
    When I switch page
    Then selections, results, filters, recordings and transfers are kept
    And each page is one click or shortcut away: Ctrl+0 to Ctrl+7, Ctrl+comma, F1 and F11
    And page shortcuts wait while a confirmation is open

  @WRK-07
  Scenario: Home
    When I open Home
    Then every task can be started from it
    And it states what is loaded and what is running, without judging the robot
    And opening a task never starts a robot operation

  @WRK-08
  Scenario: Appearance
    When I change theme or text size (90, 100, 115, 130 or 150 percent)
    Then open pages change at once without losing zoom, playback, drafts or jobs
    And the choice is restored at the next start
    And PDFs keep their print palette

  @WRK-09
  Scenario: Preferences that cannot be read or written
    When the preferences file is damaged
    Then defaults are used and the file is not overwritten until I change a setting
    And one unusable optional value falls back alone
    When saving fails
    Then I am told and the earlier settings stay in effect

  @WRK-10
  Scenario: Help
    When I press F1 or "How to"
    Then a searchable guide opens offline at the topic for that page

  @WRK-11
  Scenario: Close
    When I close the application
    Then I am asked about unsaved recordings and checklists before anything stops
    And declining keeps everything running
    And accepting stops all workers and connections
