# Every scenario carries a stable ID. Tests name the IDs they prove (see docs/architecture.md, "Traceability").
@connection
Feature: Connect to a robot
  A robot technician connects once, by IP address, and every page works with that robot.
  The application reads from the robot. It never moves it.

  Background:
    Given the application is open
    And no robot is connected

  @CON-01
  Scenario: Connect with an address only
    When I enter a valid IPv4 or IPv6 address, choose a model and connect
    Then live joint data starts without a username or password
    And I am told that payload information needs an SSH password
    And the address is saved for next time

  @CON-02
  Scenario: Connect with an SSH password
    Given I entered an SSH password and left the username blank
    When I connect
    Then the username "root" is used
    And after live data starts, the saved installation is downloaded and shown
    And the blank installation name means "default.installation" in "/programs"

  @CON-03
  Scenario Outline: Invalid connection details are refused before any network use
    When I connect with <field> set to <value>
    Then I see "<message>" and the field is marked
    And no network connection is attempted

    Examples:
      | field                | value         | message                                       |
      | address              | robot.local   | Enter a valid robot IP address                |
      | installation name    | a/b           | Enter a filename                              |
      | installation folder  | programs      | must be an absolute robot path                |

  @CON-04
  Scenario: The model is set from live geometry
    Given I selected a model that does not match the robot
    When the joint angles, TCP pose and TCP offset fit exactly one robot size
    Then the model is changed to that size and the screen says it was set from live data
    But when they fit none, or my selection is among the matches, my selection is kept

  @CON-05
  Scenario: An installation problem does not stop live data
    When the installation cannot be downloaded or read
    Then the reason is shown
    And live joints, recording and the 3D view keep working in robot base coordinates

  @CON-06
  Scenario: One robot for all pages
    Given I chose a robot with an SSH password
    When I open Logs, Backups, Flight retrieval, Program check or Robot Status
    Then the page names that robot and uses its address and credentials, without fields of its own

  @CON-07
  Scenario: Chosen without an SSH password
    Given a robot is connected without an SSH password
    When I start a download from any page
    Then nothing is transferred, and the robot panel opens and asks for the password
    And adding the password does not interrupt live data or a recording

  @CON-08
  Scenario: Work offline
    When I choose a robot for downloads only
    Then every page can download from it, and no live connection is made
    And analysing local files needs no robot at all

  @CON-09
  Scenario: Disconnect and reconnect
    Given a robot is streaming
    When I disconnect
    Then the last pose stays on screen, labelled as last received
    And an active recording is stopped and kept
    When I reconnect
    Then a fresh session starts, and nothing of the earlier one is shown as current

  @CON-10
  Scenario: The robot source is offered once per connection
    When a robot newly connects
    Then Program check and Robot Status switch to the robot as their source once
    And if I then choose a local folder, my choice is kept until another robot connects

  @trust @CON-11
  Scenario: First connection to an unknown SSH host
    When a robot presents an SSH key that is not saved
    Then I am shown its fingerprint and asked to accept, with "No" as the default
    And the key is saved only after I accept and the login succeeds
    And later downloads from that robot do not ask again

  @trust @CON-12
  Scenario: A robot's SSH key has changed
    When the key differs from the saved one
    Then I am shown the old and new fingerprints and asked again
    And accepting replaces only that host's key, after a successful connection
    And declining leaves the saved key unchanged and nothing is downloaded
    And a second change during the retry is refused

  @trust @CON-13
  Scenario: An unanswered trust question
    When I do not answer within 60 seconds, or I cancel the job
    Then the key is rejected, the worker is released and the question closes
    And the rest of the window keeps running while the question is open

  @addresses @CON-14
  Scenario: Saved addresses
    When I connect to a robot, choose one or back one up
    Then its address appears once, in canonical form, in every address list
    And up to 50 addresses are kept, and a full list keeps those it has and does not stop the work
    And removing an address in Settings does not disconnect the robot

  @CON-15
  Scenario: Connect or change robot from any page
    When I open the robot panel in the top bar
    Then I can connect, disconnect or change to another robot without leaving the page
    And a robot that I used before in this session is filled in with its own login, which no other robot gets
    And changing robot during a recording asks first, and keeps the stopped recording
