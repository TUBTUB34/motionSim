@programs
Feature: Check a robot program
  A static review of program sources. Sources are never executed.

  @PRG-01
  Scenario: Choose sources
    When I choose a folder, a ZIP or TAR backup, or single files
    Then every URP is listed, and paths tell programs with the same name apart
    And each is paired with its script in the same folder and its referenced installation
    And archives are read without extraction, and links and unsafe names are ignored

  @PRG-02
  Scenario: Pull programs from the robot
    When I pull programs
    Then only URP, script and installation files are downloaded, keeping their folders
    And "/program" is used only when "/programs" does not exist
    And a source that changes during the download discards the whole snapshot
    And names that Windows cannot store, or that differ only in case, are refused
    And existing downloads are never overwritten

  @PRG-03
  Scenario: Review a program
    When I select a program
    Then payload, TCP, acceleration, velocity, blend, distance, wait and processing checks run
    And every finding names its script lines, source value and reference

  @PRG-04
  Scenario: Incomplete sources
    When the script is missing
    Then a limited metadata review says so once
    When the installation is missing, ambiguous or invalid
    Then the review continues with a visible warning

  @PRG-05
  Scenario: Uncertainty is kept
    Then values from uncertain program flow are labelled estimates
    And runtime values, branches and joint-space distances stay unresolved
    And an unconfirmed robot family gets no numeric pass
    And motion version 2 overlaps are not called skipped waypoints

  @PRG-06
  Scenario: Units, comments and strings
    Then degrees, radians, metres and time overrides are read as URScript defines them
    And calls inside comments, strings and definitions are not counted

  @PRG-07
  Scenario: Own limits
    When I enter joint or TCP velocity and acceleration limits
    Then they replace the general guidance and the findings say which was used

  @PRG-08
  Scenario: Rated findings
    Then findings are numbered P-01 onwards, rated Critical to Info, with a specific fix
    And equal findings are combined with all their lines, and different values are never combined
    And the health score follows the rule printed in the report
    And a program with no issues scores 100

  @PRG-09
  Scenario: Export the program PDF
    When I export
    Then the PDF holds the score, findings, observations to verify, prioritised actions, source hashes and references
    And it says it is not a certification
    And changing the sources or options invalidates the shown review first

  @PRG-10
  Scenario: Filter on screen
    When I filter the checks
    Then the list changes and the PDF still holds every finding
