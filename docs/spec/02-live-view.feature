@live @viewer
Feature: Watch the robot live
  The technician sees the arm, its state and its measurements as the controller reports them.

  @VIEW-01
  Scenario: Live arm
    When live joint samples arrive
    Then the selected model is drawn in its measured pose with the official meshes
    And no arm is drawn before the first sample

  @VIEW-02
  Scenario Outline: All supported models are drawable offline
    Given the model <model>
    Then its mesh and nominal kinematics are bundled with the application

    Examples:
      | model |
      | UR3, UR5, UR10 |
      | UR3e, UR5e, UR7e, UR10e, UR12e, UR16e |
      | UR8 Long, UR15, UR18, UR20, UR30 |

  @VIEW-03
  Scenario: Compare robot sizes
    When I open the size comparison
    Then I see published reach and payload for 22 model names
    And names without official geometry are marked reference only and cannot be simulated

  @VIEW-04
  Scenario: Camera
    When I drag left, drag right or scroll
    Then the view rotates, pans or zooms, in live and recorded views alike
    And "Reset camera" recentres the robot without changing the locked reference

  @VIEW-05
  Scenario Outline: Align the view
    When I align the view to <frame>
    Then <result>
    And the numeric TCP readout stays in robot base coordinates

    Examples:
      | frame            | result                                                                    |
      | World (mounting) | the saved mounting orientation is shown                                   |
      | Robot base       | the base is upright at the origin                                         |
      | Live TCP         | the pose at the moment of selection becomes a fixed reference until chosen again |

  @VIEW-06
  Scenario: Overlays
    When I turn the grid, axes, live TCP, installation TCP, payload, labels or information on or off
    Then only the display changes, and the choice lasts for the session

  @VIEW-07
  Scenario: Preview a tool
    When I choose a preview tool, its opening and its working point
    Then the tool follows the flange and is labelled as a visual preview
    And if the chosen TCP is unavailable, the preset is used and the fallback is labelled
    And TCP, payload and robot settings are not changed

  @VIEW-08
  Scenario: Correct a wrong mounting
    When I turn the base rotation or tilt in 45 degree steps, or type an angle
    Then the views of that robot use the adjusted mounting and are labelled as adjusted
    And "Use saved" restores the saved mounting
    And recordings of other robots are not turned
    And connecting to another address clears the live adjustment
    And nothing is written to the robot, the installation or a recording

  @VIEW-09
  Scenario: Status readings
    Then controller, safety, motion, joint, TCP, electrical, I/O, tool and payload readings are grouped with units
    And unknown state codes keep their number
    And fields the controller does not provide say "Unavailable on this controller", never zero or healthy

  @VIEW-10
  Scenario: Script line
    When a program runs
    Then the program state and controlling URScript line are shown
    And line zero, an unavailable line and an active line are distinguished
    And the text says it is not the PolyScope program-tree line

  @stream @VIEW-11
  Scenario: Stream health is stated honestly
    Then the status shows the frames per second actually received
    When no sample arrives for 2 seconds
    Then the status says the link is slow and still connected, and the pose is labelled last received
    When no sample arrives for 60 seconds
    Then the connection is reported as lost

  @stream @VIEW-12
  Scenario: The robot closes a working stream
    When the controller drops a stream that had delivered samples
    Then it is reopened for up to 60 seconds, at most once every 2 seconds
    And if it drops again within 120 seconds the requested rate steps down: 125, 50, 25, 10 Hz
    And a robot that never streamed fails at once with the real reason

  @stream @VIEW-13
  Scenario: Older firmware
    When the controller rejects optional fields
    Then they are left out and the stream continues with the rest
    But a missing required field or a wrong type closes the connection with a reason

  @VIEW-14
  Scenario: Separate simulator window
    When I open the separate simulator
    Then it shows live motion or the loaded recording beside my other work
    And it shares the connection and the playback position
