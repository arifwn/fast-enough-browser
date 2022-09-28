import unittest
import os

if __name__ == '__main__':
    loader = unittest.TestLoader()

    directory = os.path.dirname(os.path.realpath(__file__))
    suites = []
    for filename in os.listdir(directory):
        d = os.path.join(directory, filename)
        if os.path.isdir(d):
            print(d)
            suite = loader.discover(d, '*_test.py')
            suites.append(suite)

    runner = unittest.TextTestRunner()
    for suite in suites:
        runner.run(suite)
