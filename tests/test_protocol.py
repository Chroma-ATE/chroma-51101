"""Checks the protocol layer against the examples in the 51101-8 manual (sec. 3.5)."""
import unittest

from tclogger.protocol import build_packet, crc16, decode_value


def h(s):
    return bytes.fromhex(s)


class TestProtocol(unittest.TestCase):
    def test_manual_requests(self):
        self.assertEqual(build_packet(0x10), h("A5107B2C"))           # ping
        self.assertEqual(build_packet(0x00, h("00")), h("A5000061E3"))  # read CH1
        self.assertEqual(build_packet(0x02, h("00")), h("A502006083"))  # read CH1 type
        self.assertEqual(build_packet(0x82, h("0001")), h("A58200014300"))  # set CH1 K
        self.assertEqual(build_packet(0x84, h("03")), h("A5840342E2"))  # filter MV_8

    def test_manual_responses_crc(self):
        for resp in ("A550A59D98", "A540800000 0030E1".replace(" ", ""),
                     "A542005143", "A5C201F143", "A5C4037322"):
            b = h(resp)
            self.assertEqual(crc16(b[:-2]), b[-2] | b[-1] << 8, resp)

    def test_decode(self):
        self.assertEqual(decode_value(h("80000000")).status, "OPEN")
        self.assertAlmostEqual(decode_value(h("FFFFFB2E")).value, -0.1234)  # manual example
        self.assertAlmostEqual(decode_value(h("0003D090")).value, 25.0)


if __name__ == "__main__":
    unittest.main()
