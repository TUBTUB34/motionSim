@commissioning
Feature: Record a commissioning review

  @CHK-01
  Scenario: A new review
    When I start a review
    Then fourteen sourced topics are listed as "Not reviewed"
    And the page says recorded items are not verified automatically

  @CHK-02
  Scenario: Record evidence
    When I set a topic to Recorded, Action needed or Not applicable and write a note
    Then the draft survives page changes and filtering

  @CHK-03
  Scenario: Save and open
    When I save and open the review again
    Then all details, notes and dates are the same
    And a failed save keeps the earlier file
    And files that are malformed, unknown or over 1 MiB are refused without changing the draft

  @CHK-04
  Scenario: Export CSV
    When I export
    Then every topic and its sources are written with formula-safe cells
    And the draft still counts as unsaved

  @CHK-05
  Scenario: Unsaved edits
    When I open, replace or close with unsaved edits
    Then I am asked first
