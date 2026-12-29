@backup
Feature: Back up robot data

  @BAK-01
  Scenario: Complete backup
    When I name a project, choose a folder and create a complete backup
    Then programs, apps, both logs and flight reports are archived in one TAR
    And it is saved as "Project-YYYY-MM-DD.tar" with the UTC date
    And an existing file is never overwritten: a unique suffix is added

  @BAK-02
  Scenario: Selected items
    When I tick any combination of programs, apps, logs and flight reports
    Then only those are read
    And ticking none is refused

  @BAK-03
  Scenario: Missing and unreadable sources
    When a source does not exist
    Then it is skipped and listed
    But an access or archive error stops the backup and is reported
    And a file that the robot was still writing is saved and named
    And when nothing exists, no archive is created

  @BAK-04
  Scenario: The robot copy is removed last
    When the download is complete, size-checked and on disk
    Then the temporary archive is removed from the robot
    But when the download fails or is cancelled, the robot copy is kept and its path is shown
    And when only the clean-up fails, I am told the backup was saved and where the copy remains

  @BAK-05
  Scenario: Opening the page is harmless
    When I open Backups
    Then nothing runs on the robot until I choose "Create backup"
    And the page says this is not a controller image or a UR Support File
