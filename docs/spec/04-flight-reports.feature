@flights
Feature: Analyse flight recordings
  Recordings from the controller, or from Live monitor, are charted, replayed and reported.

  @FLT-01
  Scenario: Browse the project's recordings
    When I open Flight reports
    Then I see the recordings of the active project only, newest first and grouped by day and robot
    And each shows its time and program instead of a file name
    And a recording that is in several backups, or also in the Flight reports folder, is listed once
    And configuration archives, statistics files, unfinished downloads and unregistered files are not offered

  @FLT-02
  Scenario: Open a recording
    When I select a recording
    Then charts, details, script and playback all switch to it
    And if it cannot be read, the reason is shown and the previous recording stays

  @FLT-03
  Scenario Outline: Damaged and oversized recordings
    When I open a recording with <problem>
    Then <outcome>

    Examples:
      | problem                              | outcome                                        |
      | more than 256 MiB of telemetry       | it is refused with the limit                   |
      | more than 250,000 samples            | it is refused with the limit                   |
      | more than 256 columns                | it is refused with the limit                   |
      | missing or malformed values          | the values stay gaps                           |
      | duplicate or backward timestamps     | they are reported and never bridged            |
      | duplicate named columns              | it is refused                                  |
      | an unreadable saved installation     | it opens with a warning                        |

  @FLT-04
  Scenario: Read measurements
    When I choose a joint, a measurement, or all readings
    Then I see recorded position, velocity, acceleration, current, torque, temperature, voltage and control mode with units
    And target torque is labelled target, and actual torque is never estimated from current
    And acceleration derived from velocity is labelled derived
    And channels that were not recorded are stated as unavailable

  @FLT-05
  Scenario: Compare joints
    When I tick joints and choose actual, target or both
    Then they are overlaid or shown separately, on shared or per-joint scales
    And changing the layout keeps the selection and playback time

  @FLT-06
  Scenario: Navigate the charts
    When I pan, zoom, hover, click, or change the X axis to timestamp, elapsed time or script line
    Then all charts and the playhead stay together
    And "Reset zoom" shows the whole recording
    And angles can be shown in degrees

  @FLT-07
  Scenario: Protective stops
    When a recording holds protective stops
    Then each is shaded, its onset is marked, and it can be chosen from a list
    And choosing one jumps there and shows the recorded values around it
    And a stop is not shaded across missing records

  @FLT-08
  Scenario: Replay
    When I play, pause, restart, scrub or change speed
    Then the robot, readouts and script line follow the recorded sample
    And joints interpolate across the angular boundary and TCP rotation along the shortest arc
    And nothing is interpolated across a gap
    And playback stops at the end

  @FLT-09
  Scenario: Model and mounting of a recording
    Then the arm model comes from the recorded dimensions, and an unknown model is not guessed
    And the dimensions are found under the names that older and newer controllers give their file
    And the mounting comes from the recording's installation or its program's set_gravity
    And when they disagree, set_gravity is used with a warning
    And a recording never takes the connected robot's mounting
    And without either, the arm is shown upright

  @FLT-10
  Scenario: Full-size playback
    When I choose full-size playback
    Then the simulator shows the recording with the same playback position and controls
    And live data continues underneath
    And switching back to live pauses the recording where it was

  @FLT-11
  Scenario: Export a flight PDF
    When I export
    Then the PDF covers the whole recording and all six joints, whatever is on screen
    And it holds identity, a plain summary, joint statistics, charts per joint and data-quality notes
    And it states measurements only: no limits inferred and no verdict

  @retrieval @FLT-12
  Scenario: List recordings on the robot
    When I refresh
    Then dates, sizes and names are listed from one metadata request
    And only recordings that the project does not hold yet are shown, unless I ask for all
    And an empty folder is told apart from a missing or unreadable one
    And a failed refresh or another robot clears the old listing

  @retrieval @FLT-13
  Scenario: Download recordings
    When I download the selected or all new recordings
    Then each file is checked before and after transfer, validated, and only then added to the robot's backup file
    And without a backup file, one is started under the name that a backup would have
    And one failed file does not stop the others
    And playback in progress is not interrupted

  @retrieval @FLT-14
  Scenario: Robots are kept apart
    Then recordings are kept per verified SSH identity and controller serial
    And the same file name on two robots never collides
    And a batch stops if the identity changes during a reconnect

  @retrieval @FLT-15
  Scenario: Interrupted downloads
    When the connection drops briefly
    Then it is retried with increasing delay, for as long as files keep arriving
    When it stays away, I cancel, or a remote file changes
    Then recordings that arrived whole are kept, and the others stay in the list as new

  @retrieval @FLT-16
  Scenario: Follow the project
    When I switch projects
    Then analysis and retrieval both show the new project
    And a recording from anywhere else can still be opened as a file
