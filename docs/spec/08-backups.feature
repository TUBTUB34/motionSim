@backup
Feature: Back up robot data
  Each robot has one backup file per backup day in the project. Logs and Flight reports read it and add to it.

  @BAK-01
  Scenario: Complete backup
    When I create a complete backup
    Then programs, apps, both logs and flight reports are saved in one TAR in the active project
    And it is named "Project-IP-YYYY-MM-DD.tar" with the UTC date
    And a backup on a later day makes a new file, and never changes the earlier one
    And a second backup on one day drops programs deleted on the robot, but keeps every recording

  @BAK-02
  Scenario: Selected items
    When I tick any combination of programs, apps, logs and flight reports
    Then only those are read
    And ticking none is refused

  @BAK-03
  Scenario: Missing and unreadable sources
    When a source does not exist
    Then it is skipped and listed
    And a file that cannot be read is named, the rest is saved, and the backup is called incomplete
    And when nothing exists, no backup file is made

  @BAK-04
  Scenario: The connection drops
    Given files are downloaded one by one and packed on this computer
    When the connection is lost for good, or I cancel
    Then every file that arrived whole is in the backup file, and the backup is called incomplete
    And the next backup downloads only what is missing
    And even when the application is killed, files that arrived are used by the next backup

  @BAK-05
  Scenario: Opening the page is harmless
    When I open Backups
    Then nothing runs on the robot until I choose "Back up"
    And the page says this is not a controller image or a UR Support File

  @BAK-06
  Scenario: Several robots at once
    When I enter several IP addresses
    Then every address with a robot is backed up into its own file, a few at a time
    And an address where nothing answers is reported within seconds and does not stop the others
    And each robot shows its own progress and result

  @BAK-07
  Scenario: Nothing is downloaded twice
    Given the project already holds logs, recordings or an earlier backup of this robot
    When I back up
    Then files with the same size and time are taken from this computer
    And a file that held only logs or recordings becomes the complete backup
