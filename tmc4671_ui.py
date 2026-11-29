import math
from PyQt6.QtWidgets import QMessageBox,QVBoxLayout,QGroupBox,QComboBox,QLabel,QApplication,QDialog,QTextEdit,QPushButton
from helper import res_path,classlistToIds,updateListComboBox,qtBlockAndCall
from PyQt6.QtCore import QTime, QTimer
from PyQt6.QtCore import Qt,QMargins
from PyQt6.QtGui import QColor, QPalette
import main
from base_ui import WidgetUI
from optionsdialog import OptionsDialog,OptionsDialogGroupBox

from PyQt6.QtCharts import QChart, QChartView, QLineSeries, QValueAxis
from base_ui import CommunicationHandler
from cogging_polar_widget import CoggingPolarWidget, parse_cogging_table


ext_notice = """External encoder forwards the encoder
selection of the Axis (if available).
Please select the encoder there."""

hall_notice = """Using hall sensors as the main position
source is not recommended"""

aenc_notice = """Enter CPR as the amount of phases per 
revolution (Single pole SinCos = 1 CPR)"""

class TMC4671Ui(WidgetUI,CommunicationHandler):

    STATES = ["uninitialized","waitPower","Shutdown","Running","EncoderInit","EncoderFinished","HardError","OverTemp","IndexSearch","FullCalibration","ExternalEncoderInit","PI Autotune", "CoggingCalibration", "SlewRateCalibration", "NONE"]

    def __init__(self, main=None, unique=0):
        WidgetUI.__init__(self, main,'tmc4671_ui.ui')
        CommunicationHandler.__init__(self)
        self.axis = 0
        self.init_done = False
        self.main = main #type: main.MainUi

        self.axis = unique

        self.anti_coggingEnable = False
        self.cogging_lead_us = 0
        self.cogging_harmonics = []
        self.cogging_scale = 1.0
        self.axis_cpr = -1
        self.current_angle_rad = None
        self.last_live_cogging = None
        self.cogging_supported = False
        self.cogging_dialog = None
        self.cogging_text = ""
        self.max_datapoints = 10000
        self.max_datapointsVisibleTime = 30
        self.adc_to_amps = 0#2.5 / (0x7fff * 60.0 * 0.0015)

        self.hwversion = 0
        self.hwversions = []
        self.versionWarningShow = True
        self.vext = 0
        self.vint = 0

        self.startTime = QTime.currentTime()
        self.chartLastX = 0

        self.timer = QTimer(self)
        self.timer_status = QTimer(self)
    
        self.pushButton_align.clicked.connect(self.alignEnc)
        self.pushButton_autotunepid.clicked.connect(self.autotunePid)
        self.pushButton_cogging.clicked.connect(self.coggingDetection)
        self.pushButton_resetCoggingTable.clicked.connect(self.resetCoggingTable)
        self.pushButton_reloadCoggingTable.clicked.connect(self.reloadCoggingTable)
        self.tabWidget.currentChanged.connect(self.tabChanged)
        self.doubleSpinBox_coggScale.setMinimum(-3.2767)
        self.doubleSpinBox_coggScale.setMaximum(3.2767)
        self.doubleSpinBox_coggScale.setSingleStep(0.001)
        self.doubleSpinBox_coggScale.setDecimals(4)
        #self.initUi()
        
        self.timer.timeout.connect(self.updateTimer)
        self.timer_status.timeout.connect(self.updateStatus)

   
        # Chart setup
        self.chart = QChart()
        self.chart.setBackgroundRoundness(5)
        self.chart.setMargins(QMargins(0,0,0,0))
        self.chartXaxis = QValueAxis(self.chart)
        # use Application.instance().palette().dark().color() but with 50% opacity
        self.chartXaxis.setGridLineColor(QColor(QApplication.instance().palette().dark().color().red(),QApplication.instance().palette().dark().color().green(),QApplication.instance().palette().dark().color().blue(),128))
        

        self.chart.addAxis(self.chartXaxis,Qt.AlignmentFlag.AlignBottom)

        self.chartYaxis_Amps = QValueAxis(self.chart)
        self.chartYaxis_Temps = QValueAxis(self.chart)
        # use Application.instance().palette().dark().color() but with 25% opacity
        self.chartYaxis_Amps.setGridLineColor(QColor(QApplication.instance().palette().dark().color().red(),QApplication.instance().palette().dark().color().green(),QApplication.instance().palette().dark().color().blue(),64))
        self.chartYaxis_Temps.setGridLineColor(QColor(QApplication.instance().palette().dark().color().red(),QApplication.instance().palette().dark().color().green(),QApplication.instance().palette().dark().color().blue(),64))
        self.chart.setBackgroundBrush(QApplication.instance().palette().window())
        
        self.chart.addAxis(self.chartYaxis_Amps,Qt.AlignmentFlag.AlignLeft)
        
        self.lines_Amps = QLineSeries(self.chart)
        self.lines_Amps.setName("Torque A")
        self.lines_Amps.setUseOpenGL(True)

        self.chart.addSeries(self.lines_Amps)
        self.lines_Amps.setColor(QColor("cornflowerblue"))
        self.lines_Amps.attachAxis(self.chartYaxis_Amps)
        self.lines_Amps.attachAxis(self.chartXaxis)
        
        self.lines_Flux = QLineSeries(self.chart)
        self.lines_Flux.setName("Flux A")
        self.lines_Flux.setOpacity(0.5)
        self.lines_Flux.setUseOpenGL(True)
        
        self.chart.addSeries(self.lines_Flux)
        self.lines_Flux.setColor(QColor("limegreen"))

        self.lines_Flux.attachAxis(self.chartYaxis_Amps)
        self.lines_Flux.attachAxis(self.chartXaxis)
        
        self.lines_Cogging = QLineSeries(self.chart)
        self.lines_Cogging.setName("Cogging A")
        self.lines_Cogging.setOpacity(0.5)
        self.lines_Cogging.setUseOpenGL(True)
        self.chart.addSeries(self.lines_Cogging)
        self.lines_Cogging.setColor(QColor("purple"))
        self.lines_Cogging.attachAxis(self.chartYaxis_Amps)
        self.lines_Cogging.attachAxis(self.chartXaxis)
        
        self.lines_Temps = QLineSeries(self.chart)
        self.lines_Temps.setName("Temp °C")
        self.lines_Temps.setColor(QColor("orange"))
        self.lines_Temps.setOpacity(0.5)
        self.lines_Temps.setUseOpenGL(True)
        self.chart.addAxis(self.chartYaxis_Temps,Qt.AlignmentFlag.AlignRight)
        self.chart.addSeries(self.lines_Temps)
        self.lines_Temps.attachAxis(self.chartYaxis_Temps)
        self.lines_Temps.attachAxis(self.chartXaxis)
        self.chartYaxis_Temps.setMax(100)

        self.chartXaxis.setMax(10)
        self.chartYaxis_Amps.setMax(20)
        self.graphWidget_Amps.setRubberBand(QChartView.RubberBand.VerticalRubberBand)
        self.graphWidget_Amps.setChart(self.chart) # Set the chart widget

        # Set graph theme colors
        self.chart.legend().setLabelBrush(QApplication.instance().palette().text())
        for ax in self.chart.axes():
            ax.setLabelsBrush(QApplication.instance().palette().text())
 

        # Cogging Polar Chart setup (replace placeholder widget from .ui)
        idx = self.gridLayout_4.indexOf(self.graphWidget_Cogging)
        row, col, rowSpan, colSpan = self.gridLayout_4.getItemPosition(idx)
        self.graphWidget_Cogging.deleteLater()
        self.graphWidget_Cogging = CoggingPolarWidget(self)
        self.gridLayout_4.addWidget(self.graphWidget_Cogging, row, col, rowSpan, colSpan)

        self.graphWidget_Cogging.set_speeds(
            self.spinBox_coggLowRpm.value(),
            self.spinBox_coggHighRpm.value(),
        )
        self.spinBox_coggLowRpm.valueChanged.connect(self.updateCoggingSpeedSettings)
        self.spinBox_coggHighRpm.valueChanged.connect(self.updateCoggingSpeedSettings)
        self.checkBox_coggLowSpeed.toggled.connect(self.updateCoggingCurveVisibility)
        self.checkBox_coggHighSpeed.toggled.connect(self.updateCoggingCurveVisibility)
        self._styleCoggingLegend()
        self.updateCoggingInfoPanel()


        self.checkBox_advancedpid.stateChanged.connect(self.advancedPidChanged)
        self.lastPrecP = self.checkBox_P_Precision.isChecked()
        self.lastPrecI = self.checkBox_I_Precision.isChecked()
        self.buttonGroup_precision.buttonToggled.connect(self.changePrecision)

        self.pushButton_hwversion.clicked.connect(self.showVersionSelectorPopup)
        self.comboBox_mtype.currentIndexChanged.connect(self.motorselChanged)
        self.motor_type_to_index = {}
        self.comboBox_enc.currentIndexChanged.connect(self.encselChanged)
        self.encoder_type_to_index = {}

        self.checkBox_abnpol.stateChanged.connect(self.abnpolClicked)

        self.pushButton_calibrate.clicked.connect(lambda : self.send_command("tmc","calibrate",self.axis))
        self.checkBox_fluxdissipate.stateChanged.connect(lambda x : self.send_value("tmc","fluxbrake",val=1 if x else 0,instance=self.axis))

        # Messageboxes
        self.calmsg = QMessageBox()
        self.calmsg.setIcon(QMessageBox.Icon.Warning)
        self.calmsg.setWindowTitle(self.tr("Calibration required"))
        self.calmsg.setText(self.tr("A calibration of ADC offsets and encoder settings is required."))
        self.calmsg.setInformativeText(self.tr("Please set up the encoder and motor parameters correctly, apply power and start the full calibration by clicking OK or Cancel and start the calibration manually later once everything is set up.\n\nCertain ADC and encoder settings are stored in flash to accelerate the startup.\nIf a new board is used a new calibration must be done."))
        self.calmsg.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)

        # Callbacks
        self.register_callback("tmc","temp",self.updateTemp,self.axis,int)
        self.register_callback("sys","vint",self.vintCb,0,int)
        self.register_callback("sys","vext",self.vextCb,0,int)
        self.register_callback("tmc","acttrq",self.updateCurrent,self.axis,str)

        self.register_callback("tmc","pidPrec",self.precisionCb,self.axis,int)
        self.register_callback("tmc","torqueP",self.spinBox_tp.setValue,self.axis,int)
        self.register_callback("tmc","torqueI",self.spinBox_ti.setValue,self.axis,int)
        self.register_callback("tmc","fluxP",self.spinBox_fp.setValue,self.axis,int)
        self.register_callback("tmc","fluxI",self.spinBox_fi.setValue,self.axis,int)
        self.register_callback("tmc","fluxoffset",lambda x : self.doubleSpinBox_fluxoffset.setValue(x*self.adc_to_amps),self.axis,int)
        self.register_callback("tmc","seqpi",self.checkBox_advancedpid.setChecked,self.axis,int)

        self.register_callback("tmc","tmctype",self.tmcChipTypeCB,self.axis,str,typechar='?')
        self.register_callback("tmc","state",self.stateCb,self.axis,str,typechar='?')

        self.register_callback("tmc","mtype",lambda x : self.comboBox_mtype.setCurrentIndex(self.motor_type_to_index.get(x,0)),self.axis,int)
        self.register_callback("tmc","poles",self.spinBox_poles.setValue,self.axis,int)
        self.register_callback("tmc","encsrc",lambda x : self.comboBox_enc.setCurrentIndex(self.encoder_type_to_index.get(x,0)),self.axis,int)
        self.register_callback("tmc","cpr",self.spinBox_cpr.setValue,self.axis,int)

        self.register_callback("tmc","iScale",self.setCurrentScaler,self.axis,float)

        self.register_callback("tmc","encsrc",self.encsCb,self.axis,str,typechar='!')
        self.register_callback("tmc","mtype",self.motsCb,self.axis,str,typechar='!')
        self.register_callback("tmc","tmcHwType",self.hwVersionsCb,self.axis,str,typechar='!')
        self.register_callback("tmc","tmcHwType",self.hwtcb,self.axis,int,typechar='?')
        self.register_callback("tmc","abnindex",self.checkBox_abnIndex.setChecked,self.axis,int,typechar='?')
        self.register_callback("tmc","abnpol",self.checkBox_abnpol.setChecked,self.axis,int,typechar='?')
        self.register_callback("tmc","combineEncoder",self.checkBox_combineEncoders.setChecked,self.axis,int,typechar='?')
        self.register_callback("tmc","invertForce",self.checkBox_invertForce.setChecked,self.axis,int,typechar='?')
        self.register_callback("tmc","svpwm",self.checkBox_svpwm.setChecked,self.axis,int,typechar='?')
        self.register_callback("tmc","fluxbrake",self.checkBox_fluxdissipate.setChecked,self.axis,int,typechar='?')

        self.filter_type_to_index = {}
        self.register_callback("tmc","trqbq_mode",self.filtersCb,self.axis,str,typechar='!')
        self.register_callback("tmc","trqbq_mode",self.comboBox_torqueFilter.setCurrentIndex,self.axis,int)
        self.register_callback("tmc","trqbq_f",self.spinBox_torqueFilterFreq.setValue,self.axis,int)
    
        self.register_callback("tmc","calibrated",self.calibrated,instance=self.axis,conversion=int)
        
        self.register_callback("tmc","coggingTable",self.updateCogging,self.axis,str)
        self.register_callback("tmc","calibrateCogging",self.coggingDetectionMsg,self.axis,str)
        self.register_callback("tmc","cogging",self.anticoggingStatus,self.axis,int,typechar='?')
        self.register_callback("tmc","coggingScale",self.coggingScaleCb,self.axis,int)
        self.register_callback("axis","pos",self.updateAxisPos,self.axis,int)
        self.register_callback("axis","cpr",self.updateAxisCpr,self.axis,int)
        
        self.checkBox_combineEncoders.stateChanged.connect(self.extEncoderChanged)


    def torqueFilterChanged(self,v):
        self.spinBox_torqueFilterFreq.setEnabled(v > 0)
        if v in self.filter_type_to_index:
            self.send_value("tmc","trqbq_mode",val=self.filter_type_to_index[v],instance=self.axis)



    # TODO do not send updates when window is moved. Blocks serial port receive on windows
    def showEvent(self,event):
        self.init_ui()
        if self.isEnabled():
            self.timer.start(50)
            self.timer_status.start(250)

    # Tab is hidden
    def hideEvent(self,event):
        self.timer.stop()
        self.timer_status.stop()
        
    def coggingSupportedCb(self, info):
        self.cogging_supported = (info != -1)
        self.updateMotorUI()
        
    def anticoggingStatus(self, data):
        self.anti_coggingEnable = (data == 1)
        self.graphWidget_Cogging.set_live_cogging(self.last_live_cogging, self.anti_coggingEnable)
        self.updateMotorUI()

    def motorselChanged(self, val):
        self.updateMotorUI()

    def updateMotorUI(self):
        data = self.comboBox_mtype.currentData()
        supported_motor = (data == 2 or data == 3) # stepper or bldc

        self.spinBox_poles.setEnabled(supported_motor)
        self.doubleSpinBox_fluxoffset.setEnabled(supported_motor)
        self.checkBox_fluxdissipate.setEnabled(supported_motor)
        self.pushButton_autotunepid.setEnabled(supported_motor)
        
        # Cogging visibility depends on motor support AND firmware command existence
        cogging_enabled = supported_motor and self.cogging_supported
        self.pushButton_cogging.setEnabled(cogging_enabled)
        self.checkBox_cogging.setEnabled(cogging_enabled)
        self.groupBox_anticogging.setEnabled(cogging_enabled)
        self.tabWidget.setTabEnabled(1, cogging_enabled)


        # If anti-cogging was enabled, notify user and disable it before graying out
        self.checkBox_cogging.setChecked(self.anti_coggingEnable)
        if self.anti_coggingEnable:
            if not supported_motor:
                #msg = QMessageBox(QMessageBox.Icon.Information,self.tr("Anti-Cogging"),self.tr("Auto-disabling Anti-Cogging on this motor"))
                #msg.exec()
                self.checkBox_cogging.setChecked(False)

        if(data == 3):
            self.checkBox_svpwm.setEnabled(True)
        else:
            self.checkBox_svpwm.setEnabled(False)

    def extEncoderChanged(self,idx):
        val = self.comboBox_mtype.currentData()
        self.checkBox_invertForce.setEnabled(val)
        if not val:
            self.checkBox_invertForce.setChecked(False)
        else:
            self.send_command("tmc","invertForce",self.axis)


    def abnpolClicked(self,val):
        if val:
            self.checkBox_abnpol.setText("ABN polarity (HIGH)")
        else:
            self.checkBox_abnpol.setText("ABN polarity (LOW)")

    def encselChanged(self,val):
        data = self.comboBox_enc.currentData()
        self.checkBox_abnIndex.setVisible(data == 1) # abnIndex selectable if ABN encoder selected

        self.checkBox_abnpol.setVisible(data == 1)
        
        if(data == 5):
            self.label_encoder_notice.setText(ext_notice)
        if(data == 4):
            self.label_encoder_notice.setText(hall_notice)
        if(data == 2 or data == 3):
            self.label_encoder_notice.setText(aenc_notice)


        self.label_encoder_notice.setVisible(data == 5 or data == 4 or data == 3 or data == 2) # Visible for ext, hall and aenc
        #self.checkBox_abnpol.setEnabled(data == 1)

        self.spinBox_cpr.setVisible(data == 1 or data == 2 or data == 3)
        self.label_cpr.setVisible(data == 1 or data == 2 or data == 3)

        self.checkBox_combineEncoders.setVisible(data == 1 or data == 2 or data == 3 or data == 4)
        self.checkBox_invertForce.setVisible(data == 1 or data == 2 or data == 3 or data == 4)
        self.checkBox_invertForce.setEnabled(self.checkBox_combineEncoders.isChecked())
        

    def updateCurrent(self,torqueflux):
        tflist = [(int(v)) for v in torqueflux.split(":")]
        
        flux = None
        cogging = None
        torque = abs(tflist[0])
        if len(tflist) >= 2:
            flux = tflist[1]
        if len(tflist) >= 3:
            cogging = tflist[2]
            
        currents = complex(torque, flux if flux is not None else 0)
        try:
            torque = abs(float(torque))
            
            if self.adc_to_amps != 0:
                amps = currents * self.adc_to_amps
                txt = f"Torque: {amps.real:+.3f}A"
                
                total_amps = abs(amps.real)
                if flux is not None:
                    txt += f"\nFlux: {amps.imag:+.3f}A"
                    total_amps += abs(amps.imag)
                if cogging is not None:
                    c_amps = cogging * self.adc_to_amps
                    txt += f"\nCogging: {c_amps:+.3f}A"
                    total_amps += abs(c_amps)
                if flux is not None or cogging is not None:
                    txt += f"\nTotal: {total_amps:.3f}A"
                
                self.label_Current.setText(txt)

            else:
                amps = 100*currents / 0x7fff # percent
                txt = str(round(amps.real,3))+"%"
                self.label_Current.setText(txt)
                
            self.progressBar_power.setValue(int(abs(currents)))

            self.chartLastX = self.startTime.msecsTo(QTime.currentTime()) / 1000
            self.lines_Amps.append(self.chartLastX,amps.real)
            self.lines_Flux.append(self.chartLastX,abs(amps.imag))
            
            cogging_val = 0
            if cogging is not None:
                if self.adc_to_amps != 0:
                    cogging_val = cogging * self.adc_to_amps
                else:
                    cogging_val = 100 * cogging / 0x7fff
                self.lines_Cogging.append(self.chartLastX, cogging_val)
                self.last_live_cogging = cogging_val
                self.graphWidget_Cogging.set_live_cogging(cogging_val, self.anti_coggingEnable)
                if self.tabWidget.currentWidget() == self.tab_6:
                    self.updateCoggingLiveLabels()
            
            if(self.lines_Amps.count() > self.max_datapoints):
                self.lines_Amps.remove(0)
                self.lines_Flux.remove(0)
                
            if self.lines_Cogging.count() > self.max_datapoints:
                self.lines_Cogging.remove(0)
                
            scalemax = max(abs(amps.imag), abs(amps.real), abs(cogging_val))
            if(scalemax > self.chartYaxis_Amps.max()):
                self.chartYaxis_Amps.setMax(round(scalemax,2)) # increase range
                
            if cogging_val < self.chartYaxis_Amps.min():
                self.chartYaxis_Amps.setMin(round(cogging_val, 2)) # increase range downwards

            self.chartXaxis.setMax(self.chartLastX)
            self.chartXaxis.setMin(max(self.lines_Amps.at(0).x(),max(0,self.chartLastX-self.max_datapointsVisibleTime)))

        except Exception as e:
            self.main.log("TMC update error: " + str(e))

    def updateCogging(self, data):
        try:
            lead_us, harmonics = parse_cogging_table(str(data))
            self.cogging_lead_us = lead_us
            self.cogging_harmonics = harmonics
            self.graphWidget_Cogging.set_model(lead_us, harmonics)
            self.updateCoggingInfoPanel()
        except Exception as e:
            self.main.log("TMC cogging update error: " + str(e))

    def updateTemp(self,t):
        t = t/100.0
        if(t > 150 or t < -20):
            return
        self.label_Temp.setText(str(round(t,2)) + "°C")

        # Amps updates faster and gives the current timestamp
        self.lines_Temps.append(self.chartLastX+1,t)
        if(self.lines_Temps.count() > self.max_datapoints):
            self.lines_Temps.remove(0)

        
        if(t > self.chartYaxis_Temps.max()):
            self.chartYaxis_Temps.setMax(round(t)) # increase range
    
    def updateVolt(self):
        t = "Mot: {:2.2f}V".format(self.vint)
        t += "\nIn: {:2.2f}V".format(self.vext)
        self.label_volt.setText(t)

    def vintCb(self,v):
        self.vint = v/1000

    def vextCb(self,v):
        self.vext = v/1000
        self.updateVolt()

    def stateCb(self,state):
        intstate = int(state)
        if(len(self.STATES) > intstate):
            self.label_state.setText(self.STATES[intstate])
        else:
            self.label_state.setText(state)

    def updateTimer(self):
        self.send_command("tmc","acttrq",self.axis)
        if self.tabWidget.currentWidget() == self.tab_6:
            if self.axis_cpr > 0 or self.spinBox_cpr.value() > 0:
                self.send_command("axis","pos",self.axis)
            if self.axis_cpr == -1:
                self.send_command("axis","cpr",self.axis)
        
        
    def updateStatus(self):
        self.send_command("tmc","temp",self.axis)
        self.send_command("tmc","state",self.axis)
        self.send_commands("sys",["vint","vext"])

    def submitMotor(self):
        mtype = self.comboBox_mtype.currentData()
        self.send_value("tmc","mtype",val=mtype,instance=self.axis)

        poles = self.spinBox_poles.value()
        self.send_value("tmc","poles",val=poles,instance=self.axis)

        self.send_value("tmc","cpr",val=self.spinBox_cpr.value(),instance=self.axis)

        enc = self.comboBox_enc.currentData()
        self.send_value("tmc","encsrc",val=enc,instance=self.axis)

        self.send_value("tmc","abnindex",val = 1 if self.checkBox_abnIndex.isChecked() else 0,instance=self.axis)
        self.send_value("tmc","abnpol",val = 1 if self.checkBox_abnpol.isChecked() else 0,instance=self.axis)

        self.send_value("tmc","combineEncoder",val = 1 if self.checkBox_combineEncoders.isChecked() else 0,instance=self.axis)
        self.send_value("tmc","invertForce",val = 1 if self.checkBox_invertForce.isChecked() else 0,instance=self.axis)
        self.send_value("tmc","cogging",val = 1 if self.checkBox_cogging.isChecked() else 0,instance=self.axis)
        self.send_value("tmc","coggingScale",val=self.horizontalSlider_coggmag.value(),instance=self.axis)
        
    def submitPid(self):
        # PIDs
        seq = 1 if self.checkBox_advancedpid.isChecked() else 0
        self.send_value("tmc","seqpi",val=seq,instance=self.axis)

        tp = self.spinBox_tp.value()
        self.send_value("tmc","torqueP",val=tp,instance=self.axis)

        ti = self.spinBox_ti.value()
        self.send_value("tmc","torqueI",val=ti,instance=self.axis)

        fp = self.spinBox_fp.value()
        self.send_value("tmc","fluxP",val=fp,instance=self.axis)

        fi = self.spinBox_fi.value()
        self.send_value("tmc","fluxI",val=fi,instance=self.axis)

        prec = self.checkBox_I_Precision.isChecked() | (self.checkBox_P_Precision.isChecked() << 1)
        self.send_value("tmc","pidPrec",val=prec,instance=self.axis)
        self.send_value("tmc","svpwm",val=1 if self.checkBox_svpwm.isChecked() else 0,instance=self.axis)
        
    def changePrecision(self,button,checked):
        rescale = (16 if checked else 1/16)
        if(button == self.checkBox_I_Precision):
            if(self.lastPrecI != checked):
                self.spinBox_ti.setValue(int(self.spinBox_ti.value() * rescale))
                self.spinBox_fi.setValue(int(self.spinBox_fi.value() * rescale))
        if(button == self.checkBox_P_Precision):
            if(self.lastPrecP != checked):
                self.spinBox_tp.setValue(int(self.spinBox_tp.value() * rescale))
                self.spinBox_fp.setValue(int(self.spinBox_fp.value() * rescale))

        self.lastPrecP = self.checkBox_P_Precision.isChecked()
        self.lastPrecI = self.checkBox_I_Precision.isChecked()

    def precisionCb(self,val):
        self.checkBox_I_Precision.setChecked(val & 0x1)
        self.checkBox_P_Precision.setChecked(val & 0x2)

    def advancedPidChanged(self,state):
        self.checkBox_P_Precision.setEnabled(state)
        self.checkBox_I_Precision.setEnabled(state)
        if(state):
            pass
        else:
            self.checkBox_P_Precision.setChecked(False)
            self.checkBox_I_Precision.setChecked(False)
   
    def showVersionSelectorPopup(self):
        selectorPopup = OptionsDialog(TMC_HW_Version_Selector(self.tr("TMC Version"),self,self.axis),self)
        selectorPopup.exec()
        self.send_command("tmc","tmcHwType",self.axis,'!')
        self.send_command("tmc","tmcHwType",self.axis,'?')
       
    def hwVersionsCb(self,v):
        entriesList = v.split("\n")
        entriesList = [m.split(":") for m in entriesList if m]
        self.hwversions = {int(entry[0]):entry[1] for entry in entriesList}

    def hwtcb(self,t):
        self.hwversion = int(t)
        
        self.label_hwversion.setText(self.hwversions[self.hwversion])
        if self.hwversion == 0 and self.versionWarningShow and len(self.hwversions) > 0:
            # no version set. ask user to select version
            self.versionWarningShow = False
            QTimer.singleShot(100,self.showVersionSelectorPopup) # return this function but show popup with a tiny delay
             
        else:
            self.versionWarningShow = False

    def init_ui(self):
        # clear graph
        self.startTime = QTime.currentTime()
        self.chartLastX = 0
        self.lines_Amps.clear()
        self.lines_Temps.clear()
        self.lines_Flux.clear()
        self.lines_Cogging.clear()
        self.clearCoggingGraph()
        self.chartYaxis_Amps.setMin(0)
        self.chartYaxis_Temps.setMin(0)
        self.chartYaxis_Temps.setMax(90)
        try:
            # Fill encoder source types
            self.send_commands("tmc",["mtype","encsrc","tmcHwType","trqbq_mode"],self.axis,'!')
            self.send_commands("tmc",["tmctype","tmcHwType","iScale","calibrated","trqbq_f","coggingScale"],self.axis)
            self.send_command("tmc","cogging",self.axis,'?')

            # Check if cogging is supported
            self.get_value_async("tmc", "cmdinfo", self.coggingSupportedCb, self.axis, conversion=int, adr=44)
            self.getMotor()
            self.getPids()
            if not self.init_done:
                self.doubleSpinBox_fluxoffset.valueChanged.connect(lambda v : self.send_value("tmc","fluxoffset",v/self.adc_to_amps,instance=self.axis))
                self.pushButton_submitmotor.clicked.connect(self.submitMotor)
                self.pushButton_submitpid.clicked.connect(self.submitPid)
                self.comboBox_torqueFilter.currentIndexChanged.connect(self.torqueFilterChanged)
                self.spinBox_torqueFilterFreq.valueChanged.connect(lambda x : self.send_value("tmc","trqbq_f",x,instance=self.axis))
                self.horizontalSlider_coggmag.valueChanged.connect(self.coggingScaleChanged)
                self.doubleSpinBox_coggScale.valueChanged.connect(self.coggingSpinBoxChanged)
                self.init_done = True

            # Check if calibrated
            if self.tabWidget.currentWidget() == self.tab_6:
                self.reloadCoggingTable()
        except Exception as e:
            self.main.log("Error initializing TMC tab. Please reconnect: " + str(e))
            return False
        return True

    def tmcChipTypeCB(self,type : str):
        if not type.startswith("TMC"):
            self.main.log("Can not find TMC")
            self.groupBox_tmc.setTitle("Driver (not connected)")
            self.setEnabled(False)
            self.timer.stop()
            self.timer_status.stop()
        else:
            self.groupBox_tmc.setTitle(type)
            self.setEnabled(True)

    def calibrated(self,v):
        v = int(v)
        if not v and self.isEnabled() and self.comboBox_mtype.currentIndex() != 0 and self.comboBox_enc.currentIndex() != 0:
            # Warning displayed
            def cb(ret):
                if ret == QMessageBox.StandardButton.Ok:
                    self.send_command("tmc","calibrate",self.axis)
            self.calmsg.finished.connect(cb)
            self.calmsg.open()


    def encsCb(self,encsrcs):
        updateListComboBox(combobox=self.comboBox_enc,reply=encsrcs,dataSep="=",lookup=self.encoder_type_to_index,dataconv=int)

    def filtersCb(self,filters):
        updateListComboBox(combobox=self.comboBox_torqueFilter,reply=filters,dataSep="=",lookup=self.filter_type_to_index,dataconv=int)
        self.send_command("tmc","trqbq_mode",self.axis)

    def motsCb(self,mots):
        updateListComboBox(combobox=self.comboBox_mtype,reply=mots,dataSep="=",lookup=self.motor_type_to_index,dataconv=int)

    def autotunePid(self):
        self.pushButton_autotunepid.setEnabled(False)
        def f(res):
            self.pushButton_autotunepid.setEnabled(True)
            if(res):
                msg = QMessageBox(QMessageBox.Icon.Information,"PID autotuning",res)
                msg.exec()
            self.getPids()

        self.get_value_async("tmc","pidautotune",f,self.axis,typechar='?')
        self.main.log("Started PID tuning")

    def alignEnc(self):
        self.pushButton_align.setEnabled(False)
        def f(res):
            self.pushButton_align.setEnabled(True)
            if(res):
                msg = QMessageBox(QMessageBox.Icon.Information,"Encoder align",res)
                msg.exec()

        self.get_value_async("tmc","encalign",f,self.axis,typechar='?')
        self.main.log("Started encoder alignment")
        
    def coggingDetectionMsg(self, data):
        if data:
            msg_text = str(data)
            status = 0
            # Parsing du nouveau format: ("message de log",0)
            if msg_text.startswith('("') and msg_text.endswith(')'):
                parts = msg_text.rsplit('",', 1)
                if len(parts) == 2:
                    text_part = parts[0][2:] # Remove '("'
                    try:
                        status = int(parts[1][:-1]) # Remove ')'
                        msg_text = text_part
                    except ValueError:
                        pass
            
            # Append new message to the accumulated text
            if self.cogging_text:
                self.cogging_text += "\n"
            self.cogging_text += msg_text
            
            if self.cogging_dialog is None:
                # Create and show a resizable QDialog with a QTextEdit
                self.cogging_dialog = QDialog(self)
                self.cogging_dialog.setWindowTitle(self.tr("Cogging calibration"))
                self.cogging_dialog.setMinimumSize(500, 400)
                
                layout = QVBoxLayout(self.cogging_dialog)
                
                self.cogging_text_edit = QTextEdit()
                self.cogging_text_edit.setReadOnly(True)
                layout.addWidget(self.cogging_text_edit)
                
                close_btn = QPushButton(self.tr("Close"))
                close_btn.clicked.connect(self.cogging_dialog.close)
                layout.addWidget(close_btn)
                
                self.cogging_dialog.show()
                # Reset state when closed
                def on_finish():
                    self.cogging_dialog = None
                    self.cogging_text = ""
                    self.cogging_text_edit = None
                    self.timer.start(50)
                    self.timer_status.start(250)
                self.cogging_dialog.finished.connect(on_finish)
            
            # Update text and scroll to bottom
            self.cogging_text_edit.setText(self.cogging_text)
            self.cogging_text_edit.verticalScrollBar().setValue(self.cogging_text_edit.verticalScrollBar().maximum())
            
            # Automatically handle end of calibration
            if status == 1:
                self.pushButton_cogging.setEnabled(True)
                self.timer.start(50)
                self.timer_status.start(250)
                self.reloadCoggingTable()
                self.send_command("tmc", "cogging", self.axis, '?')
        
    def coggingDetection(self):
        self.pushButton_cogging.setEnabled(False)
        self.timer.stop()
        self.timer_status.stop()
        self.send_command("tmc","calibrateCogging", self.axis)
        self.main.log("Started cogging detection")

    def tabChanged(self, index):
        # Automatically reload the cogging table when its tab is selected
        if self.tabWidget.widget(index) == self.tab_6:
            self.reloadCoggingTable()
            if self.axis_cpr == -1:
                self.send_command("axis", "cpr", self.axis)

    def _styleCoggingLegend(self):
        dark = self.palette().color(QPalette.ColorRole.Window).lightness() < 128
        low_hex = "#38bdf8" if dark else "#2563eb"
        high_hex = "#fb923c" if dark else "#ea580c"
        live_hex = "#34d399" if dark else "#10b981"
        self.checkBox_coggLowSpeed.setStyleSheet(f"QCheckBox {{ color: {low_hex}; font-weight: 600; }}")
        self.checkBox_coggHighSpeed.setStyleSheet(f"QCheckBox {{ color: {high_hex}; font-weight: 600; }}")
        self.label_coggLiveTorque.setStyleSheet(f"QLabel {{ color: {live_hex}; font-weight: 600; }}")
        self.label_coggCalcTorque.setStyleSheet(f"QLabel {{ color: {low_hex}; }}")

    def updateCoggingSpeedSettings(self):
        self.graphWidget_Cogging.set_speeds(
            self.spinBox_coggLowRpm.value(),
            self.spinBox_coggHighRpm.value(),
        )
        self.updateCoggingInfoPanel()

    def updateCoggingCurveVisibility(self):
        self.graphWidget_Cogging.set_curve_visibility(
            self.checkBox_coggLowSpeed.isChecked(),
            self.checkBox_coggHighSpeed.isChecked(),
        )

    def updateAxisCpr(self, val):
        if val > 0:
            self.axis_cpr = val

    def updateAxisPos(self, val):
        cpr = self.axis_cpr if self.axis_cpr > 0 else self.spinBox_cpr.value()
        if cpr > 0:
            angle_rad = ((val / cpr) * 2.0 * math.pi) % (2.0 * math.pi)
            self.current_angle_rad = angle_rad
            self.graphWidget_Cogging.set_current_position(angle_rad)
            if self.tabWidget.currentWidget() == self.tab_6:
                self.updateCoggingLiveLabels()

    def _formatCoggingTorque(self, val, unit, signed=False):
        abs_v = abs(val)
        if unit == "A":
            prec = 3 if abs_v < 1.0 else 2
        else:
            prec = 2 if abs_v < 10.0 else 1
        fmt = f"{{:+.{prec}f}} {{}}" if signed else f"{{:.{prec}f}} {{}}"
        return fmt.format(val, unit)

    def updateCoggingInfoPanel(self):
        m = self.graphWidget_Cogging.get_metrics()
        unit = m["unit"]
        count = m["harmonic_count"]
        self.label_coggHarmonics.setText(f"{count} / 20")
        self.label_coggLeadUs.setText(f"{m['lead_us']} µs")

        if count > 0:
            sorted_harms = sorted(self.cogging_harmonics, key=lambda h: h.order)
            tip_lines = [self.tr("Active harmonics (sorted by order):")]
            for h in sorted_harms:
                tip_lines.append(
                    f"k={h.order}: A₀={h.a0:.1f} Iq, φ₀={h.phase_rad:+.3f} rad, ΔA={h.speed_delta:+d}"
                )
            self.label_coggHarmonics.setToolTip("\n".join(tip_lines))
            self.label_coggLowP2p.setText(self._formatCoggingTorque(m["low_p2p"], unit))
            self.label_coggHighP2p.setText(self._formatCoggingTorque(m["high_p2p"], unit))
            atten = m["attenuation_pct"]
            if m["low_p2p"] > 1e-9:
                self.label_coggDamping.setText(f"{-atten:+.1f}%")
            else:
                self.label_coggDamping.setText("0.0%")
        else:
            self.label_coggHarmonics.setToolTip("")
            self.label_coggLowP2p.setText("—")
            self.label_coggHighP2p.setText("—")
            self.label_coggDamping.setText("—")

        self.updateCoggingLiveLabels(metrics=m)

    def updateCoggingLiveLabels(self, metrics=None):
        if metrics is None:
            metrics = self.graphWidget_Cogging.get_metrics()
        unit = metrics["unit"]
        if self.current_angle_rad is not None:
            self.label_coggAngle.setText(f"{math.degrees(self.current_angle_rad):.1f}°")
        else:
            self.label_coggAngle.setText("—°")

        if metrics["calc_low"] is not None:
            self.label_coggCalcTorque.setText(
                self._formatCoggingTorque(metrics["calc_low"], unit, signed=True)
            )
        else:
            self.label_coggCalcTorque.setText("—")

        if self.last_live_cogging is not None:
            self.label_coggLiveTorque.setText(
                self._formatCoggingTorque(self.last_live_cogging, unit, signed=True)
            )
        else:
            self.label_coggLiveTorque.setText("—")

    def clearCoggingGraph(self):
        self.cogging_lead_us = 0
        self.cogging_harmonics = []
        self.graphWidget_Cogging.clear_model()
        self.updateCoggingInfoPanel()

    def resetCoggingTable(self):
        self.send_value("tmc", "coggingTable", 0, instance=self.axis)
        self.clearCoggingGraph()
        self.send_command("tmc", "cogging", self.axis, '?')

    def reloadCoggingTable(self):
        self.clearCoggingGraph()
        self.send_command("tmc", "coggingTable", self.axis, '?')

    def coggingScaleChanged(self, val):
        scale = val / 10000.0
        self.cogging_scale = scale
        qtBlockAndCall(self.doubleSpinBox_coggScale, self.doubleSpinBox_coggScale.setValue, scale)
        self.graphWidget_Cogging.set_scale(scale)
        self.updateCoggingInfoPanel()
        self.send_value("tmc", "coggingScale", val=val, instance=self.axis)

    def coggingSpinBoxChanged(self, val):
        self.cogging_scale = val
        slider_val = int(round(val * 10000.0))
        qtBlockAndCall(self.horizontalSlider_coggmag, self.horizontalSlider_coggmag.setValue, slider_val)
        self.graphWidget_Cogging.set_scale(val)
        self.updateCoggingInfoPanel()
        self.send_value("tmc", "coggingScale", val=slider_val, instance=self.axis)

    def coggingScaleCb(self, val):
        scale = val / 10000.0
        self.cogging_scale = scale
        qtBlockAndCall(self.horizontalSlider_coggmag, self.horizontalSlider_coggmag.setValue, val)
        qtBlockAndCall(self.doubleSpinBox_coggScale, self.doubleSpinBox_coggScale.setValue, scale)
        self.graphWidget_Cogging.set_scale(scale)
        self.updateCoggingInfoPanel()

    def getMotor(self):
        commands=["mtype","poles","encsrc","cpr","abnindex","abnpol","combineEncoder","invertForce","fluxbrake","calibrated"]
        self.send_commands("tmc",commands,self.axis)


    def getPids(self):
        commands = ["pidPrec","torqueP","torqueI","fluxP","fluxI","seqpi","svpwm"]
        self.send_commands("tmc",commands,self.axis)

        

    def setCurrentScaler(self,x):
        self.send_command("tmc","fluxoffset",self.axis)
        self.doubleSpinBox_fluxoffset.setEnabled(x > 0)
        self.doubleSpinBox_fluxoffset.setMaximum(round((0x7fff*x) / 3))
        if(x != self.adc_to_amps):
            self.adc_to_amps = x
            self.graphWidget_Cogging.set_unit_conversion(x)
            self.updateCoggingInfoPanel()
            if(x > 0):
                self.chartYaxis_Amps.setMax(round((0x7fff*x) / 10))


class TMC_HW_Version_Selector(OptionsDialogGroupBox,CommunicationHandler):

    def __init__(self,name,parent : TMC4671Ui,instance):
        self.parent = parent
        OptionsDialogGroupBox.__init__(self,name,parent)
        CommunicationHandler.__init__(self)
        self.typeBox = QGroupBox("Hardware Version")
        self.typeBoxLayout = QVBoxLayout()
        self.typeBox.setLayout(self.typeBoxLayout)
        self.axis = instance

    def initUI(self):
        vbox = QVBoxLayout()
        self.infolabel = QLabel(self.tr("Warning: Selecting the incorrect hardware version can lead to damage to the hardware or injury.\nSeveral calibration constants and safety features depend on the correct selection."))
        vbox.addWidget(self.infolabel)
        self.combobox = QComboBox()
        vbox.addWidget(self.combobox)
        self.setLayout(vbox)

    def onclose(self):
        self.remove_callbacks()


    def apply(self):
        self.send_value("tmc","tmcHwType",self.combobox.currentData(),instance=self.axis) # current data
        self.parent.init_ui() # Update TMC UI in case capabilities have changed
    
    def typeCb(self,entries):
        #print("Reply",entries)
        entriesList = entries.split("\n")
        entriesList = [m.split(":") for m in entriesList if m]
        for m in entriesList:
            self.combobox.addItem(m[1],m[0])
        self.get_value_async("tmc","tmcHwType",lambda val : self.combobox.setCurrentIndex(self.combobox.findData(val)),self.axis,int)

    def readValues(self):
        self.get_value_async("tmc","tmcHwType",self.typeCb,self.axis,str,typechar='!')

