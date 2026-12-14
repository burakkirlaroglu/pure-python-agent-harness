import json
import tempfile
import unittest
from pathlib import Path
from harness.config import get_provider
from harness.runner import Harness
from harness.skills import SkillRegistry
from harness.skill_selector import selection_messages, validate_choice
from harness.permission_engine import PermissionEngine
from harness.tools import list_files


class AutoSkillsV83(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ws = self.root/'workspace'
        self.ws.mkdir()
        self.state = self.root/'state'
        self.skills = self.root/'skills'
        self.skills.mkdir()
        self.make_skill('debugging', 'Analyze software errors')
        self.make_skill('private', 'Not eligible for automation', disabled=True)

    def make_skill(self, name, description, disabled=False):
        folder = self.skills/name
        folder.mkdir()
        (folder/'SKILL.md').write_text(
            f'---\nname: {name}\ndescription: {description}\n'
            f'disable-model-invocation: {str(disabled).lower()}\n---\n# Instructions for {name}\n',
            encoding='utf-8')

    def harness(self, model):
        return Harness(self.ws,self.state,get_provider('ollama'),lambda *_:False,
                       model_call=model, skills_root=self.skills,
                       permission_approval=lambda *_: 'deny')

    def test_auto_select_and_ephemeral_instructions(self):
        calls=[]
        def model(provider,messages,tools):
            calls.append((messages,tools))
            if len(calls)==1:
                return {'role':'assistant','content':json.dumps({'skill':'debugging','reason':'bug'})}
            return {'role':'assistant','content':'fixed'}
        h=self.harness(model)
        h.enable_auto_skills()
        self.assertEqual(h.ask('Find a bug'),'fixed')
        self.assertEqual(calls[0][1],[])
        self.assertNotIn('Instructions for debugging', str(calls[0]))
        self.assertIn('Instructions for debugging',str(calls[1]))
        self.assertNotIn('Instructions for debugging',str(h.messages))
        self.assertEqual(h.skill_mode,'auto')
        self.assertIsNone(h.active_skill)
        self.assertIn('skill_auto_selection',h.audit_file.read_text())

    def test_invalid_unknown_and_disabled_are_not_loaded(self):
        skills=SkillRegistry(self.skills).discover()
        for response in [
            {'content':'not json'},
            {'content':'{"skill":"private","reason":"yes"}'},
            {'content':'{"skill":"absent","reason":"yes"}'},
            {'content':'{"skill":"debugging","reason":"yes"}', 'tool_calls':[{'id':'x'}]},
        ]:
            self.assertIsNone(validate_choice(response,skills).name)

    def test_none_choice(self):
        self.assertIsNone(validate_choice({'content':'{"skill":null,"reason":"none"}'},
                         SkillRegistry(self.skills).discover()).name)

    def test_manual_selection_overrides_auto(self):
        counter=[]
        def model(provider,messages,tools):
            counter.append(tools)
            return {'role':'assistant','content':'ok'}
        h=self.harness(model)
        h.enable_auto_skills()
        h.select_skill('debugging')
        self.assertEqual(h.ask('debug'),'ok')
        self.assertEqual(len(counter),1)
        self.assertEqual(h.skill_mode,'manual')

    def test_auto_selection_failure_falls_back_without_tools(self):
        calls=[]
        def model(provider,messages,tools):
            calls.append(tools)
            if len(calls)==1: raise ValueError('selector failure')
            return {'role':'assistant','content':'ok'}
        h=self.harness(model);h.enable_auto_skills()
        self.assertEqual(h.ask('hello'),'ok')
        self.assertEqual(len(calls),2)

    def test_list_files_inside_workspace_no_permission_prompt_or_docker(self):
        (self.ws/'hello.py').write_text('x=1')
        asked=[]
        engine=PermissionEngine(self.ws,self.state,'s',lambda *x:asked.append(x) or 'deny')
        self.assertTrue(engine.authorize('list_files',{'path':'.'}).allowed)
        self.assertIn('hello.py',list_files(self.ws))
        self.assertEqual(asked,[])

    def test_read_listing_even_in_dontask_plan(self):
        for mode in ('default','plan','dontAsk','acceptEdits'):
            e=PermissionEngine(self.ws,self.state,'s',lambda *_:'deny',mode=mode)
            self.assertTrue(e.authorize('list_files',{'path':'.'}).allowed)

    def test_metadata_excludes_disabled_skill(self):
        items=SkillRegistry(self.skills).discover()
        self.assertNotIn('private',str(selection_messages('hello',items)))

if __name__=='__main__': unittest.main()
