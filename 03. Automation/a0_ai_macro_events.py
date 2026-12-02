import pandas as pd
from a1_backtest_data import *
import logging

#######################################################################################
#AI PROMPT ANALYSIS
#######################################################################################

if __name__ == "__main__":

    #LOGGING
    log_path = Path(__file__).parent.parent / '02. Outputs' / '00. Logs' / '_task_ai_briefing.txt'
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=log_path,
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s'
    )
    logging.info('AI Macro Events: Pipeline Started')

    #CONFIGURATION
    backtest_config = get_backtest_config()
    json_io_manager = JSONIOManager()
    gemini_api_key_manager = APIKeyManager(
        json_io_manager=json_io_manager,
        service='google_gemini',
        key_ids=gemini_api_keys,
        daily_limit=10,
        minute_limit=10
    )
    gemini_client = GeminiAI(
        api_key_manager=gemini_api_key_manager
    )
    ai_api_storage = DataStorage(
        base_path= Path(__file__).parent.parent / '00. Market Context' / '00. Market Briefing' / '00. Macro Events'
    )

    #RESEARCH - AI - PROMPT & CONTEXT WINDOW
    prompt_mapping = backtest_config['prompt_mapping']
    context_mapping = backtest_config['context_mapping']
    model = backtest_config['model_selected']
    today = dt.datetime.now().strftime('%Y-%m-%d')
    prompt_name = f'{today} - Gemini - Weekly Macro Events'

    temperature = backtest_config['model_temperature']

    system_instruction = (
        context_mapping.loc[
            context_mapping['input_options'] == 'macro_context',
            'context'
        ].iloc[0]
    )

    prompt = (
        prompt_mapping.loc[
            prompt_mapping['input_options'] == 'research_prompt_macro_events',
            'prompt'
        ].iloc[0]
    )

    prompt_context = f'Date Requested: {today}\n{prompt}'

    #RESEARCH - AI RESPONSE
    response = gemini_client.prompt(
        prompt=prompt_context,
        model=model,
        temperature=temperature,
        system_instruction=system_instruction
    )

    print("Response:", response)
    logging.info(response)

    #RESEARCH - AI SAVE RESPONSE
    ai_api_storage.save_word_file(
        name=prompt_name,
        prompt=prompt_context,
        response=response,
        model=model
    )
    
    print(f"AI API response saved")
    logging.info('AI Macro: Pipeline Complete')