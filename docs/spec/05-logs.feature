@logs
Feature: Analyse robot logs

  @LOG-01
  Scenario: Fetch from the robot
    When I fetch the log
    Then the current log and its rotated ".bak" are downloaded read-only and combined into one timeline
    And overlapping incidents are counted once, and robot sessions stay separate
    And progress shows the files, size and speed

  @LOG-02
  Scenario: No rotated log
    When the ".bak" does not exist
    Then the current log is analysed and a notice says so
    But when the current log is missing, or any other error occurs, the fetch fails and the previous analysis stays

  @LOG-03
  Scenario: Logs that the project holds
    When a backup or an earlier fetch saved the logs of a robot
    Then I can open them without downloading, and the newest opens by itself when I first visit Logs
    And a fetched log is added to the robot's backup file, or starts one under the name that a backup would have

  @LOG-04
  Scenario: Open local logs
    When I open a ".txt", ".bak" or ".log"
    Then its matching partner in the same folder is included
    And files over 64 MiB are refused
    And malformed records are counted and reported

  @LOG-05
  Scenario: Chart incidents
    When I choose joints, incident types, codes and dates
    Then incidents are charted as bars, lines or points per day, week or month
    And empty periods inside the range count as zero
    And beyond 366 periods the bins widen, and beyond 18 series the rest become "Other series" with totals preserved

  @LOG-06
  Scenario: Running total
    When I tick "Aggregate"
    Then 5 incidents followed by 10 plot as 5 then 15, within the filters

  @LOG-07
  Scenario: Attribution is not invented
    Then controller warnings appear under "Controller", not under a joint
    And unmapped joints and unknown codes are reported as such

  @LOG-08
  Scenario: Details and export
    Then up to 500 latest matches are listed, and joint totals cover the whole log regardless of filters
    When I export CSV
    Then every filtered incident is written, and no cell can run as a spreadsheet formula

  @LOG-09
  Scenario: Growing log
    When the log grows during download
    Then the appended rows are included, up to the size limit
