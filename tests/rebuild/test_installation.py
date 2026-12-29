import gzip
import math
import unittest

from armchair.domain.installation import MAX_FILE_SIZE, decode_installation, numbers

# Synthetic values in the layout of UR's published PolyScope 3.2 / 5.1 examples.
CLASSIC = b"""<Installation>
<TCPSettings activePose="gripper" toolPayload="2.5" toolPayloadCenterOfGravity="0.01, 0.02, 0.1">
 <availablePoses>
  <tcp name="unused" offset="0,0,0,0,0,0"/>
  <tcp name="gripper" offset="0,0,0.2,0,0,1.5707963267948966"/>
 </availablePoses>
</TCPSettings>
<GeomFeatures><SetupFeatureContainerNode><CameraView><worldTransform>
 <WorldtoMarshal baseAngle="0.3" tiltAngle="1.5707963267948966"/>
</worldTransform></CameraView></SetupFeatureContainerNode></GeomFeatures>
</Installation>"""

# The layout of a PolyScope 5.22 file.
MODERN = b"""<Installation>
<Version major="5" minor="22" bugfix="0"/>
<TCPSettings activePose="TCP"><availablePoses>
 <tcp name="TCP" offset="0, -0.2, 0.15, 3.1416, 0, 0"/>
</availablePoses></TCPSettings>
<Features><CameraView><worldTransform>
 <WorldtoMarshal baseAngle="0.4" tiltAngle="1.2"/>
</worldTransform></CameraView></Features>
<PayloadSettings>
 <Payload name="empty" mass="1" defaultPayload="false" centerOfGravity="0,0,0"/>
 <Payload name="full" mass="3" defaultPayload="false" centerOfGravity="0,0,0.1"/>
 <Payload name="tool" mass="2" defaultPayload="true" centerOfGravity="0.01,0.02,0.03"/>
</PayloadSettings>
</Installation>"""


class InstallationTests(unittest.TestCase):
    def test_both_layouts_plain_and_compressed(self):
        for raw in (CLASSIC, gzip.compress(CLASSIC), CLASSIC.replace(b'TCPSettings', b'com.ur.view.TCPSettingsImpl')):
            data = decode_installation(raw)
            self.assertEqual((data.tcp_name, data.tcp[:3]), ('gripper', (0., 0., .2)))
            self.assertEqual((data.payload_mass, data.payload_cog), (2.5, (.01, .02, .1)))
            self.assertEqual((data.mounting, data.warnings), ((.3, math.pi / 2), ()))
        for raw in (MODERN, gzip.compress(MODERN)):
            data = decode_installation(raw)
            self.assertEqual(data.tcp, (0, -.2, .15, 3.1416, 0, 0))
            self.assertEqual((data.payload_name, data.payload_mass, data.payload_cog), ('tool', 2, (.01, .02, .03)))
            self.assertEqual((data.mounting, data.warnings), ((.4, 1.2), ()))

    def test_ambiguous_settings_are_not_guessed(self):
        data = decode_installation(CLASSIC.replace(b'activePose="gripper"', b'activePose="missing"'))
        self.assertIsNone(data.tcp)
        self.assertEqual(data.payload_mass, 2.5)
        self.assertTrue(data.warnings)
        for old, new in ((b'defaultPayload="false"', b'defaultPayload="true"'),
                         (b'defaultPayload="true"', b'defaultPayload="false"')):
            data = decode_installation(MODERN.replace(old, new))
            self.assertIsNone(data.payload_mass)
            self.assertTrue(any('ambiguous' in warning for warning in data.warnings))
            self.assertEqual(data.mounting, (.4, 1.2))

    def test_the_named_payload_wins_over_the_default_flag(self):
        data = decode_installation(MODERN.replace(b'<PayloadSettings>', b'<PayloadSettings activePayload="full">'))
        self.assertEqual((data.payload_name, data.payload_mass), ('full', 3))
        payloads = (b'<PayloadSettings defaultPayload="heavy"><payload name="light" mass="1" cog="0,0,0"/>'
                    b'<payload name="heavy" mass="5" cog="0,0,0.3"/></PayloadSettings></Installation>')
        data = decode_installation(CLASSIC.replace(b'</Installation>', payloads))
        self.assertEqual((data.payload_mass, data.payload_cog), (5, (0, 0, .3)))

    def test_what_is_missing_or_invalid_is_named(self):
        data = decode_installation(b'<Installation/>')
        self.assertEqual((data.tcp, data.payload_mass, data.mounting, len(data.warnings)), (None, None, None, 3))
        self.assertIsNone(decode_installation(CLASSIC.replace(b'toolPayload="2.5"', b'toolPayload="-1"')).payload_mass)
        data = decode_installation(CLASSIC.replace(b' toolPayloadCenterOfGravity="0.01, 0.02, 0.1"', b''))
        self.assertEqual((data.payload_mass, data.payload_cog), (2.5, None))
        self.assertTrue(data.warnings)

    def test_urcap_transforms_are_not_the_mounting(self):
        extra = b'<Contributions><WorldtoMarshal baseAngle="9" tiltAngle="9"/></Contributions></Installation>'
        self.assertEqual(decode_installation(MODERN.replace(b'</Installation>', extra)).mounting, (.4, 1.2))

    def test_hostile_files_are_refused(self):
        for text in ('nan,0,0', 'inf,0,0', '1,2', 'bad'):
            with self.assertRaises(ValueError):
                numbers(text, 3)
        for raw in (b'<Other/>', gzip.compress(b'x' * (MAX_FILE_SIZE + 1)),
                    b'<!DOCTYPE Installation [<!ENTITY x "evil">]><Installation>&x;</Installation>'):
            with self.assertRaises(ValueError):
                decode_installation(raw)
