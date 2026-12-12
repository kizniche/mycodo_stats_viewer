# -*- coding: utf-8 -*-
import os
import sys

# Import the app from the repository root, and keep it away from real files
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('OWN_IDS_FILE', os.path.join(os.path.dirname(__file__), 'no_own_ids.json'))
