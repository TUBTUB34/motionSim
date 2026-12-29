@live @recording
Feature: Monitor and record live signals

  Background:
    Given a robot is streaming

  @MON-01
  Scenario: Rolling charts
    When I choose signals and joints
    Then position, velocity, current, torque, temperature, TCP speed and TCP acceleration roll over the last 10 to 120 seconds
    And actual values are solid, targets dashed, and each joint keeps its colour
    And protective stops are shaded

  @MON-02
  Scenario: Arrange the charts
    When I choose combined or separate joints, and per-joint or shared scale
    Then the charts follow without losing the selection

  @MON-03
  Scenario: Freeze
    When I freeze the charts
    Then they hold still while data and recording continue

  @MON-04
  Scenario: Derived values are labelled and not recorded
    Then TCP acceleration is marked as derived from TCP speed
    And it does not spike across gaps, duplicates or missing samples
    And it is never written to a recording

  @MON-05
  Scenario: Record across pages
    When I start recording
    Then every streamed sample goes to a temporary file while I use other pages
    And memory use does not grow with the length of the recording

  @MON-06
  Scenario: Save a recording
    Given I stopped a recording and typed a note
    When I save it
    Then a flight-report ZIP is written to the project's Flight reports folder by default
    And it holds only channels the controller streamed, with the model, robot, note and saved mounting
    And it opens in Flight reports like any recording from a robot

  @MON-07
  Scenario: The size limit
    When a recording reaches 250,000 samples or the telemetry file limit
    Then it stops by itself, says why, and is kept for saving
    And the same happens when the disk is full, while the live view goes on

  @MON-08
  Scenario: The stream is interrupted while recording
    When the stream is reopened
    Then the recording continues after the gap
    When the connection ends, or the robot restarts and its clock begins again
    Then the recording stops and is kept for saving

  @MON-09
  Scenario: Unsaved recording
    When I close the application or discard with an unsaved recording
    Then I am asked first, and declining keeps the recording
    And starting to record before any data arrived is refused with a reason
