@diagnostics
Feature: Robot Status report
  Combines logs, recordings and program checks into an arm health report for a client.

  @STA-01
  Scenario: Analyse a local folder
    When I choose a folder with logs and recordings
    Then they are analysed locally, including subfolders
    And duplicates count once, and unreadable or omitted files are listed in the coverage
    And limits of 500 files, 40 recordings and 512 MiB are stated when reached

  @STA-02
  Scenario: Collect from the robot
    When I collect from a robot
    Then files the project already holds are reused when they match the robot's
    And only missing or changed files are downloaded
    And with nothing saved, one backup archive is downloaded into Backups
    And a manifest records the source identity and coverage

  @STA-03
  Scenario: Partial collection
    When a source is missing or fails, or I cancel
    Then completed files are kept, and the dataset never claims complete coverage
    And a cancelled collection is not analysed by itself

  @STA-04
  Scenario: Match recordings to log events
    Then an event and a recording match only on the same controller and within 2 seconds on a common clock
    And ambiguous matches are left unmatched and said to be ambiguous
    And a recording whose time zone has several meanings is compared by the controller's wall time only
    And a log time zone is never guessed; I can supply a verified offset, and the report states it

  @STA-05
  Scenario: Joint dashboard
    Then all six joints are rated Good, Monitor, Attention required or Critical by the printed rules
    And a joint without enough evidence is "Limited evidence" or "Not assessed", never healthy
    And a fault code is not called a joint failure

  @STA-06
  Scenario: Findings
    Then fault bursts within 2 seconds count once and are grouped by event class and joint
    And each finding has a severity, dates, count and trend
    And trends need at least 4 events, and a rising trend raises Low or Medium by one level
    And unknown codes are kept without an invented meaning

  @STA-07
  Scenario: Where the program struggles
    Then hot spots name the program, script lines and related Program Check findings
    And a program is never named for an event without a matching recording

  @STA-08
  Scenario: Mixed robots
    When the evidence comes from more than one controller serial
    Then no single robot status is given

  @STA-09
  Scenario: Export the client PDF
    When I enter optional client, asset and preparer details and export
    Then the PDF leads with overall status, headline numbers and top risks
    And recommendations are split into program, maintenance, application and further data
    And local paths are not printed
    And incident evidence is an appendix only when I ask for it
    And if a source file changed since the analysis, its chart is not silently replaced
