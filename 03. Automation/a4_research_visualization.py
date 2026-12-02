from functools import reduce
from io import BytesIO
from openpyxl import load_workbook
from openpyxl.drawing.image import Image
import pandas as pd
from pathlib import Path
from plotly.io import to_image
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots

'''
[Purpose]
The purpose of this file is to provide visualization tools and exporting mechanics
for visualized data and a medium of viewing the visualizations. The sourced data
classes include the following:
- DataVisualization: Uses the following libraries for visualizations
    > Plotly: Plotly figures
    > Matplotlib: Matplotlib figures
- ExcelVisualizationExport: Exports the visualizations to Excel with save functionality
- HTMLVisualizationExport: Exports the visualizations to a selected filepath in HTML
'''

#######################################################################################
#RESEARCH - DATA VISUALIZATION
#######################################################################################

class DataVisualization:

    ##########################################################################
    #DATA VISUALIZATION - LINE CHARTS
    ##########################################################################

    #DATA VISUALIZATION - LINE CHART
    def line_chart(
        self,
        df,
        series_id,
        series_name,
        x_axis,
        y_axis,
        chart_title,
        chart_width=800,
        chart_height=800
    ):
        '''
        [Function]
        Plots a line chart

        [Parameters]
        - df: pd.DataFrame with "Date" and "Series"
        - series_id: ID of series or column w/ data
        - series_name: Name of series
        - x_axis: Title of x-axis
        - y_axis: Title of y-axis
        - chart_title: Title of chart
        - chart_width: Width of chart
        - chart_heigh: Height of chart

        [Returns]
        - fig: Plotly figure
        '''

        fig = go.Figure()

        fig.add_trace(go.Scatter(
            x=df.index,
            y=df[series_id],
            mode='lines',
            name=series_name,
            line=dict(width=2)
            )
        )

        fig.update_layout(
            title=chart_title,
            xaxis_title=x_axis,
            yaxis_title=y_axis,
            xaxis=dict(tickformat='%Y-%m-%d'),
            showlegend=True,
            width=chart_width,
            height=chart_height
        )

        return fig

    #DATA VISUALIZATION - MULTIPLE LINE CHART
    def multiple_line_chart(
        self,
        series_data: dict,
        series_map: dict,
        x_axis: str,
        y_axis: str,
        chart_title: str,
        chart_width: int = 800,
        chart_height: int = 800
    ):
        '''
        [Function]
        Plots a multi-series line chart

        [Parameters]
        - series_data: dict {series_id: DataFrame}
        - series_map: dict {column_name: display_name}
        - x_axis: Title of x-axis
        - y_axis: Title of y-axis
        - chart_title: Title of chart

        [Returns]
        - fig: Plotly figure
        '''

        fig = go.Figure()

        for series_id, series_name in series_map.items():
            if series_id not in series_data:
                continue

            df = series_data[series_id]

            fig.add_trace(
                go.Scatter(
                    x=df.index,
                    y=df[series_id],
                    mode='lines',
                    name=series_name,
                    line=dict(width=2)
                )
            )

        fig.update_layout(
            title=chart_title,
            xaxis_title=x_axis,
            yaxis_title=y_axis,
            xaxis=dict(tickformat='%Y-%m-%d'),
            showlegend=True,
            width=chart_width,
            height=chart_height
        )

        return fig
    
    #DATA VISUALIZATION - LINE CHART W/ SLIDER
    def line_chart_slider(
        self,
        df: pd.DataFrame,
        value_map: dict,
        chart_title: str,
        x_axis: str,
        y_axis: str,
        chart_width: int = 1000,
        chart_height: int = 600,
    ) -> go.Figure:
        
        '''
        [Function]
        Creates an interactive line chart with a date slider (HTML-compatible). This
        function creates multiple frames for each date series

        [Parameters]
        - df: pd.DataFrame containing Date column + value columns to plot
        - value_map: {data_column_name: value_label}
        - chart_title: Title of the chart
        - x_axis: Title of the x-axis
        - y_axis: Title of the y-axis
        - chart_width: Width of the chart
        - chart_height: Height of the chart
        '''

        #DATA VISUALIZATION - CLEAN DATA
        df = df.copy()
        df.index = pd.to_datetime(df.index)
        df = df.dropna(subset=value_map.keys())

        x_vals = list(value_map.values())
        y_cols = list(value_map.keys())

        #DATA VISUALIZATION - BUILD FRAMES (ONE PER DATE)
        fig = go.Figure()
        frames = []

        for index, row in df.iterrows():
            frames.append(
                go.Frame(
                    name=str(index.date()),
                    data=[
                        go.Scatter(
                            x=x_vals,
                            y=row[y_cols],
                            mode='lines+markers',
                            line=dict(width=2),
                            marker=dict(size=6)
                        )
                    ]
                )
            )
    
        #DATA VISUALIZATION - ADD INITIAL TRACE
        initial_row = df.iloc[-1]

        fig.add_trace(
            go.Scatter(
                x=x_vals,
                y=initial_row[y_cols],
                mode='lines+markers',
                line=dict(width=2),
                marker=dict(size=6)
            )
        )

        #DATA VISUALIZATION - ADD SLIDER
        steps = [
            {
                'method': 'animate',
                'args': [[frame.name], {'mode': 'immediate'}],
                'label': frame.name
            } for frame in frames
        ]

        fig.update_layout(
            title=chart_title,
            xaxis_title=x_axis,
            yaxis_title=y_axis,
            sliders=[{
                'active': len(steps) - 1,
                'steps': steps,
                'x': 0.1,
                'len': 0.8
            }],
            width=chart_width,
            height=chart_height
        )

        fig.frames = frames

        return fig

    #DATA VISUALIZATION - LINE CHART W/ DUAL AXIS
    def line_chart_dual_axis(
        self,
        df,
        x_col,
        y1_col,
        y2_col,
        chart_title,
        chart_width: int = 1200,
        chart_height: int = 600
    ):

        '''
        [Function]
        Plots two data series on the same graph using dual y-axes
        
        [Parameters]
        - df (pd.DataFrame): Input DataFrame containing the data
        - x_col (str): Column name for the x-axis
        - y1_col (str): Column name for the first data series (left y-axis)
        - y2_col (str): Column name for the second data series (right y-axis)
        - chart_title (str): Title of the Chart
        - chart_width (int): Width of the Figure
        - chart_height (int): Height of the Figure

        [Returns]
        - fig: Plotly figure
        '''

        #CREATE FIGURE WITH SECONDARY Y-AXIS
        fig = make_subplots(specs=[[{'secondary_y': True}]])
        
        #ADD FIRST TRACE (LEFT Y-AXIS)
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df[y1_col],
                name=y1_col
            ),
            secondary_y=False
        )

        #ADD SECOND TRACE (RIGHT Y-AXIS)
        fig.add_trace(
            go.Scatter(
                x=df.index,
                y=df[y2_col],
                name=y2_col
            ),
            secondary_y=True
        )

        #UPDATE LAYOUT AND LABELS
        fig.update_layout(
            title=chart_title,
            width=chart_width,
            height=chart_height
        )

        #SET AXIS LABEL
        fig.update_xaxes(title_text=x_col)
        fig.update_yaxes(title_text=y1_col, secondary_y=False)
        fig.update_yaxes(title_text=y2_col, secondary_y=True)
        
        return fig

    #DATA VISUALIZATION - CANDLESTICK LINE CHART W/ SUBPLOTS
    def line_chart_candlestick_subplots(
        self,
        symbol_df: pd.DataFrame,
        subplot_df: pd.DataFrame,
        symbol_title: str,
        secondary_val_col: str,
        secondary_title: str,
        chart_title: str,
        chart_width: int = 1200,
        chart_height: int = 600,
        rows: int = 3,
        cols: int = 1
    ):
        
        '''
        [Function]
        Plots a Candlestick in Plot 1 and a Secondary Series in Plot 2

        [Parameters]
        - symbol_df: DataFrame of the symbol with date and OHLC columns
        - subplot_df: DataFrame of the secondary plot with columns date and value columns
        - symbol_title: Title of the symbol pulled
        - secondary_val_col: Value column name of the secondary plot
        - secondary_title: Title of the secondary plot
        - chart_title: Title of the chart
        - chart_width: Width of the chart
        - chart_height: Height of the chart
        '''

        #DATA VISUALIZATION - ALIGN VALUES IN SYMBOL AND SECONDARY PLOTS
        symbol_df = symbol_df.copy()
        subplot_df = subplot_df.copy()

        symbol_df.index = (
            pd.to_datetime(symbol_df.index)
                .tz_localize(None)
                .normalize()
        )

        subplot_df = subplot_df.reset_index()
        subplot_df.index = (
            pd.to_datetime(subplot_df.index)
                .tz_localize(None)
                .normalize()
        )

        common_dates = symbol_df.index.intersection(
            pd.to_datetime(subplot_df.index)
        )

        aligned_df = symbol_df.loc[common_dates]

        #DATA VISUALIZATION - INITIALIZE THE PLOTS
        fig = make_subplots(rows=rows, cols=cols)

        #DATA VISUALIZATION - PLOT 1 - PLOT THE CANDLESTICK OF THE SYMBOL
        fig.append_trace(
            go.Candlestick(
                x=aligned_df.index,
                open=aligned_df['open'],
                high=aligned_df['high'],
                low=aligned_df['low'],
                close=aligned_df['close'],
                name=symbol_title
            ),
            row=1,
            col=1
        )

        #DATA VISUALIZATION - PLOT 2 - PLOT THE CORRESPONDING DATASET
        fig.append_trace(
            go.Scatter(
                x=subplot_df.index,
                y=subplot_df[secondary_val_col],
                name=secondary_title
            ),
            row=3,
            col=1
        )

        fig.update_layout(
            title=chart_title,
            width=chart_width,
            height=chart_height,
            legend=dict(
                orientation='h',
                yanchor='bottom',
                y=-0.45,
                xanchor='center',
                x=0.5
            )
        )

        return fig

    ##########################################################################
    #DATA VISUALIZATION - BAR CHARTS
    ##########################################################################

    #DATA VISUALIZATION - STACKED BAR CHART
    def stacked_bar_chart(
        self,
        series_dict,
        series_dict_df,
        x_axis,
        y_axis,
        chart_title, 
        chart_width=2000, 
        chart_height=800
    ):
        
        '''
        [Function]
        Plots a stacked bar chart

        [Parameters]
        - series_dict: Dictionary of series to stack
        - series_dict_df: Dictionary of stored dataframes by series ID
        - x_axis: Name of x-axis
        - y_axis: Name of y-axis
        - chart_title: Title of chart
        - chart_width: Width of chart
        - chart_height: Height of chart

        [Returns]
        - fig: Plotly figure
        '''

        fig = go.Figure()

        for series_id, series_name in series_dict.items():

            df = series_dict_df[series_id]

            #DATA VISUALIZATION - FIRST TRACE FILLS TO X-AXIS (ZERO-LINE)
            fig.add_trace(go.Scatter(
                x=df.index,
                y=df[series_id],
                mode='lines',
                name=series_name,
                fill='tozeroy',
                stackgroup='one'
            ))

        fig.update_layout(
            title=chart_title,
            xaxis_title=x_axis,
            yaxis_title=y_axis,
            xaxis=dict(tickformat='%Y-%m-%d'),
            showlegend=True,
            width=chart_width,
            height=chart_height
        )

        return fig

    #DATA VISUALIZATION - MULTIPLE BAR CHART 
    def multiple_bar_chart(
        self,
        df, 
        x_axis, 
        y_axis, 
        chart_title,
        chart_width, 
        chart_height
    ):
        '''
        [Function]
        Creates a multi-bar chart

        [Parameters]
        - df: pd.DataFrame that contains index as x-axis and values as columns
        - x_axis: x-axis title
        - y_axis: y-axis title
        - chart_title: Title of chart
        - chart_width: Width of chart
        - chart_height: Height of chart

        [Returns]
        - fig: Plotly figure
        '''

        #VISUALIZATION OF THE MONTHLY INFLATION
        fig = go.Figure()
        
        for column in df.columns:
            fig.add_trace(
                go.Bar(
                    x=df.index,
                    y=df[column],
                    name=column
                )
            )

        fig.update_layout(
            title=chart_title,
            xaxis_title=x_axis,
            yaxis_title=y_axis,
            barmode='group',
            width=chart_width,
            height=chart_height,
            legend=dict(
                orientation='h',
                yanchor='bottom',
                y=-0.45,
                xanchor='center',
                x=0.5
            )
        )

        return fig

    ##########################################################################
    #DATA VISUALIZATION - HEAT MAPS
    ##########################################################################

    def heat_map(
        self,
        df: pd.DataFrame,
        chart_title: str = None,
        color_scale: str = 'piyg',
    ):

        '''
        [Function]
        Creates a heat map of values

        [Parameters]
        - df: pd.DataFrame of correlation matrix
        - chart_title: Title of chart
        - color_scale: Selected colorscale - defaults to Red-Yellow-Green
        '''

        fig = px.imshow(
            df,
            text_auto=True,
            color_continuous_scale=color_scale,
            zmin=-1, 
            zmax=1,
            title=chart_title
        )

        return fig

    ##########################################################################
    #DATA VISUALIZATION - HELPER FUNCTIONS
    ##########################################################################

    #DATA VISUALIZATION - HELPER FUNCTION TO MERGE DATA
    def merge_series_on_data(
        self,
        series_data: dict,
        series_ids: list[str]
    ):
        '''
        [Function]
        Merges multiple series DataFrames on a shared column

        [Parameters]
        - series_data: Dictionary containing the series_id and DataFrames
        - series_ids: List of series_id to extract from the series_data

        [Returns]
        - merged_df: Merged DataFrame containing the requested DataFrames
        '''

        dfs = []

        for series_id in series_ids:
            df = series_data[series_id].copy()
            dfs.append(df)

        merged_df = reduce(
            lambda left, right: left.join(right, how='inner'),
            dfs
        )

        return merged_df
    
#######################################################################################
#RESEARCH - EXCEL VISUALIZATION EXPORT
#######################################################################################

class ExcelVisualizationExport():

    def __init__(
        self,
        template_file_path = None,
        save_file_path = None
    ):
        
        #VISUALIZATION EXPORT - EXCEL
        self.template_file_path = template_file_path
        self.save_file_path = save_file_path
        self.wb = load_workbook(self.template_file_path)

    #VISUALIZATION EXPORT - PLOTLY - CONVERTING IMAGE TO BYTES
    def fig_bytes_convert(
        self,
        fig, 
        width=800, 
        height=600
    ):
    
        '''
        [Function]
        Convert a Plotly figure into in-memory PNG bytes for Excel embedding

        [Parameters]
        - fig: Plotly Figure
        - width: Size of the image
        - height: Size of the image

        [Returns]
        - img_bytes: Image of Plotly Figure
        '''

        img_bytes = to_image(fig, format='png', width=width, height=height)
        return BytesIO(img_bytes)
    
    #VISUALIZATION EXPORT - WRITING TO EXCEL
    def add_image(
        self,
        sheet_name: str,
        image: BytesIO,
        cell: str      
    ):
        '''
        [Function]
        Inserts a PNG image to an Excel Workbook and Worksheet

        [Parameters]
        - file_path: Filepath of the Excel file
        - sheet_name: Sheet name
        - image: BytesIO object (PNG images)
        - cell: Cell to write the image
        '''

        if sheet_name not in self.wb.sheetnames:
            raise ValueError(f'Sheet "{sheet_name}" does not exist in workbook')
        
        ws = self.wb[sheet_name]

        #VISUALIZATION EXPORT - RESET BUFFER POSITION
        image.seek(0)

        img = Image(image)
        ws.add_image(img, cell)

    #VISUALIZATION EXPORT - CONVERT IMAGE AND WRITE TO EXCEL
    def write_excel(
        self,
        fig,
        width,
        height,
        sheet_name,
        cell
    ):
        '''
        [Function]
        Combines functions fig_bytes_convert and add_image together

        [Parameters]
        - fig: Plotly Figure
        - width: Size of the image
        - height: Size of the image
        - sheet_name: Sheet name
        - cell: Cell to write the image
        '''    

        fig_to_write = self.fig_bytes_convert(
            fig=fig,
            width=width,
            height=height
        )

        self.add_image(
            sheet_name=sheet_name,
            image=fig_to_write,
            cell=cell
        )

        print(f'ExcelVisualizationExport: {fig} export complete')

    #VISUALIZATION EXPORT - SAVE EXCEL
    def save_excel(self):
        '''
        [Function]
        Saves workbook to save_file_path
        '''
        self.wb.save(self.save_file_path)

#######################################################################################
#RESEARCH - EXCEL VISUALIZATION EXPORT
#######################################################################################

class HTMLVisualizationExport:
    
    #VISUALIZATION EXPORT - HTML
    def save_html(
        self,
        fig,
        file_path: Path,
        file_name: str,
        auto_open: bool = False
    ):
        '''
        [Function]
        Saves Plotly figure to HTML format in selected filepath

        [Parameters]
        - fig: Plotly figure
        - file_path: Filepath to save
        - file_name: File name to save as
        - auto_open: Boolean to automatically open the file after saving
        '''

        save_path = file_path / file_name

        fig.write_html(
            save_path,
            include_plotlyjs='cdn',
            auto_open=auto_open,
            config={
                'displaylogo': False,
                'scrollZoom': True
            }
        )

        print(f'HTMLVisualizationExport: {file_name} export complete')

        return save_path

