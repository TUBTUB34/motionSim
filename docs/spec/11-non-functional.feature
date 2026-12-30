@nfr
Feature: Qualities that hold everywhere

  @safety @NFR-01
  Scenario: The robot is only read
    Then the application never sends motion, URScript or RTDE inputs
    And nothing is written to a robot, not even temporarily

  @security @NFR-02
  Scenario: Credentials
    Then passwords are held in memory only
    And they never appear in preferences, files, logs, object text, errors or status messages

  @security @NFR-03
  Scenario: Untrusted files
    When a file from a robot or disk is read
    Then XML entities are refused, archive members are never extracted by path, and every read has a size limit

  @security @NFR-04
  Scenario: Every SSH connection is verified
    Then every further, faster connection must present the key already approved for the first

  @reliability @NFR-05
  Scenario: Saves are all or nothing
    When a save is interrupted, cancelled or fails
    Then the previous file is intact and no partial file remains

  @reliability @NFR-06
  Scenario: Every long task can be cancelled
    When I cancel
    Then the task stops at its next checkpoint, its connections close, and its page is usable again
    And a result that arrives after cancelling is ignored

  @reliability @NFR-07
  Scenario: Slow is not broken
    When data keeps arriving, however slowly
    Then a download has no overall time limit
    But 60 seconds without data ends it with a reason

  @performance @NFR-08
  Scenario: The window stays responsive
    Then network, file parsing, analysis and PDF work never run on the UI thread
    And hidden pages do not render
    And live readouts refresh at 5 Hz while every sample is received

  @performance @NFR-09
  Scenario: Fast transfers on slow links
    Then downloads keep many reads in flight within a fixed memory bound
    And large files are read over several connections, so lost packets slow down only a part
    And folders are listed side by side
    And text and uncompressed archives are compressed on the wire
    And if the fast path is unavailable, the standard one is used and named

  @honesty @NFR-10
  Scenario: Missing is not zero
    When a value is missing, unknown or derived
    Then it is shown as such, on screen and in PDFs
    And no report claims more than its evidence

  @usability @NFR-11
  Scenario: Readable and operable
    Then text contrast is at least 4.5 to 1 in both themes
    And everything can be reached by keyboard, with visible focus
    And at the minimum window size of 1120 by 740 all actions stay reachable
    And Escape cancels a confirmation, and destructive questions default to "No"

  @reports @NFR-12
  Scenario: PDFs are fit to send
    Then every PDF is A4 with the APEX logo, page numbers and a scope note
    And long text wraps inside the page and is never cut off

  @portability @NFR-13
  Scenario: One Windows file
    Then the application is one executable that needs no Python, browser, server or internet
    And it is sharp on scaled displays
    And its offline smoke test exits 0 without touching my settings or a robot

  @compatibility @NFR-14
  Scenario: Existing data keeps working
    Then preferences, projects, recordings, download manifests and checklists written by version 2 open unchanged

  @maintainability @NFR-15
  Scenario: The architecture is enforced
    Then a test fails when a module imports against the dependency rules
    And a test fails when a scenario in this specification has no test
